---
name: access-matrix
description: Build an access-control matrix of personas against journeys, where each cell is allowed, denied, conditional or unknown with file:line evidence from role checks, authorization middleware, policy files and documented requirements, and cells where documentation and code disagree are flagged. Read-only. Use when reviewing who can do what in a system. Emits the discover:access-matrix contract.
argument-hint: "[path] [--run <id>]"
---

# access-matrix

Build the `access-matrix` contract: one cell for every persona and every kept journey,
each saying whether that persona may perform that journey, with evidence.

This phase records what the code and documents show. It does not decide who should have
access.

Reference: `${CLAUDE_PLUGIN_ROOT}/references/access-sources.md`
Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/access-matrix.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/access-matrix.example.json`

When the invoking skill asks for this contract's schema, also reply with the absolute path of `${CLAUDE_PLUGIN_ROOT}/references/contracts/access-matrix.schema.json`.

## Usage

    /discover:access-matrix [path] [--run <id>]

In this file `runfiles.py` is short for `${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py`, where
`${CLAUDE_PLUGIN_ROOT}` is this plugin's install root (if it is not substituted, resolve it
from the directory holding this SKILL.md, two levels up).

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run `runfiles.py open [path] --skill discover:access-matrix` and use
the same. `<run_dir>` below is that `directory`; read the target at `scan_root`.

## Input

You are normally handed the `personas` and `journeys` contracts, plus the `stack` and
`docs` contracts; read each from the path `runfiles.py path [path] --run <run_id> personas.json`
prints (likewise for `journeys.json`, `stack.json` and `docs.json`). The `docs` contract's `requirements[]` state who
may do what in the project's own words.

**Standalone invocation:** invoke only the inputs you were not handed, among
`discover:stack`, `discover:docs`, `discover:personas` and `discover:journeys`, in that
order, each handed `--run <run_id>` and the target, and use their output. Never re-run one you were handed.

## Output location

Claim the draft with `runfiles.py draft [path] --run <run_id> access-matrix.json`, which prints
its path, and write the contract there with `run_id` set to the run's id. Then run
`validate.py access-matrix --run <run_id>`: it seals a valid draft as `access-matrix.<run_id>.json` in the
run dir and prints that path, and leaves an invalid one a draft. Reply with the run id, the
sealed path and the summary, not the JSON. Never write into the target repo yourself; storing the contract
writes only the run database. A run holds one `access-matrix.json`; a second pass needs a new run.

## Procedure

1. Find where authorization is decided: middleware, guards, decorators and annotations,
   policy files, role and permission tables, gateway configuration, row-level security.
   Where to look is in `${CLAUDE_PLUGIN_ROOT}/references/access-sources.md`. Record every source you read in
   `sources_read`.
2. For each journey whose status is `kept`, locate the check on its entry point and the
   roles or conditions it tests. Map those to personas through each persona's `roles[]`
   and evidence.
3. Collect what the documentation says about who may do what, from the `docs`
   contract's requirements.
4. Fill one cell for every persona and every kept journey, working cluster by cluster.
   Trimmed journeys get no cell. Decide each cell with the table in
   `${CLAUDE_PLUGIN_ROOT}/references/access-sources.md`.
5. Where documentation and code disagree, record both readings in `doc_code_conflict`,
   set `access` to what the code enforces, and do not adjudicate.
6. Draft the contract as Output location says and validate it:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py access-matrix --run <run_id>

   It requires the run's sealed `personas.json` and `journeys.json`. Exit 0 means valid
   and sealed; use `python3` in place of `uv run --script` when `uv` is unavailable. Fix
   the draft and re-run until it exits 0. Then reply with the summary: counts per
   `access` value, the conflicts, and the share of cells that are `unknown`.

## Rules

- The absence of a check is never `allowed`. A cell is `allowed` on code evidence only
  when the code shows the grant: a role check the persona passes, or a route
  demonstrably registered outside the authentication middleware.
- An inference that falls short of evidence makes the cell `unknown` and adds an
  `assumptions[]` entry naming the persona and journey.
- `unknown` is a result, not a failure. Never turn it into `allowed` or `denied` to
  make the matrix look complete.
- When documentation and code disagree, record both readings in `doc_code_conflict` and
  set `access` to what the code enforces. Do not adjudicate which is right.
- Every cell has every key: `condition` null, `evidence` `[]`, `doc_evidence` `[]` and
  `doc_code_conflict` null when not applicable. A conflict whose `code_says` is
  `conditional` also needs `condition` on the cell. Each `assumptions[]` entry needs a
  `claim` and a `why_unconfirmed`.
- Read-only: execute nothing and modify nothing in the target repo; saving the contract writes only the
  run's database under `.local/runs/` (at the git top level; the main checkout's in a linked
  worktree that has none).
  No endpoint is called and no policy is evaluated against a live system.
- Never record a credential value. Record only that a credential is referenced, its
  name, and where it is read.

---
name: topology
description: Determine how a system deploys and what it depends on — components, real dependencies, third-party services, configuration, startup order, and how hard each component is to stand up. Read-only. Use when profiling an unfamiliar project for test design, deployment documentation, or onboarding. Emits the discover:topology contract.
argument-hint: "[path] [--run <id>]"
---

# topology

Determine the deployment shape of a system by reading its configuration. Emits the
`topology` contract.

**This phase never executes anything.** No container boots, no health checks, no
builds. Every factual claim carries `file:line` evidence; everything inferred but
unconfirmed goes in `assumptions[]`.

Reference: `${CLAUDE_PLUGIN_ROOT}/references/deployment-shapes.md`
Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/topology.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/topology.example.json`

When the invoking skill asks for this contract's schema, also reply with the absolute path of `${CLAUDE_PLUGIN_ROOT}/references/contracts/topology.schema.json`.

## Usage

    /discover:topology [path] [--run <id>]

In this file `runfiles.py` is short for `${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py`, where
`${CLAUDE_PLUGIN_ROOT}` is this plugin's install root (if it is not substituted, resolve it
from the directory holding this SKILL.md, two levels up).

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run `runfiles.py open [path] --skill discover:topology`
and use the same. `<run_dir>` below is that `directory`. Read `scan_root`: `path` for a
working-tree run, the snapshot of the branch for a `--ref` run.

Standalone invocation: if you were not handed a `stack` contract, invoke
`discover:stack` first, handing it `--run <run_id>` and the target, and read its contract
from the path `runfiles.py path [path] --run <run_id> stack.json` prints. Do not run the
inventory script directly.

## Output location

Emit the contract as your reply, with the run id and the sealed path. Claim the draft with
`runfiles.py draft [path] --run <run_id> topology.json`, which prints its path; write the
contract there with `run_id` set to the run's id, then validate and seal it:

    uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py topology --run <run_id>

Use `python3` in place of `uv run --script` when `uv` is unavailable. Exit 0 means valid and
sealed, and prints the sealed path; fix what it names in the draft and run it again.
Never write into the target repo yourself; storing the contract writes only the run
database. A run holds one `topology.json`; a second pass needs a new run. A sealed
`topology.json` is corrected only through
`runfiles.py revise [path] --run <run_id> topology.json`, then the same validation.
`discover:stack`, invoked with `--run <run_id>` and the target, saves its contract as
`stack.json` in the same run.

## Procedure

1. From the `stack` contract's `inventory`, read every path under `containers`,
   `iac`, `ci`, and `entrypoints`. Those files are your primary evidence.
2. Match against the signature table in `${CLAUDE_PLUGIN_ROOT}/references/deployment-shapes.md` to set `shape`.
3. Enumerate `components` — each independently deployable or independently runnable
   unit, with the evidence that shows it exists.
4. Enumerate `real_dependencies` — infrastructure the system genuinely needs (database,
   cache, queue, object store). Record how each is normally started and which config
   key points at it.
5. Enumerate `external_third_parties` — services owned by someone else. These are the
   things a consumer will likely need to substitute.
6. Determine `config_mechanism`, `ports_and_endpoints`, and `startup_sequence`.
7. For each component, write a `standup_notes` entry: difficulty per the definitions in
   the reference, the config it needs, and whether it is reachable from outside the
   process.
8. Emit the contract, then a short prose summary.

## Rules

- Read-only. If you want to know whether something works, you may not find out here —
  record it as an assumption.
- Do not describe test strategy, test boundaries, mocking, or fixtures. This phase
  reports facts about the system; consumers decide what to do with them.
- An empty `real_dependencies` list is a legitimate finding for a library or pure CLI.

---
name: critique
description: Assess the quality of a project's existing integration tests — finding over-mocking, implementation-detail assertions, non-determinism, shared state, and missing failure paths — and recommend keep, repair, replace, or delete for each. Use when auditing a test suite or before adding tests to one. Emits the test-integration:critique contract.
argument-hint: "[path] [--run <id>]"
---

# critique

Assess the integration tests this project already has. A test that passes while the
workflow is broken is worse than no test; finding those is the point of this phase.

Doctrine: `${CLAUDE_PLUGIN_ROOT}/references/test-design.md`
Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/critique.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/critique.example.json`

## Usage

    /test-integration:critique [path] [--run <id>]

In this file `runfiles.py` is short for `${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py`, where
`${CLAUDE_PLUGIN_ROOT}` is this plugin's install root (if it is not substituted, resolve it
from the directory holding this SKILL.md, two levels up).

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run `runfiles.py open [path] --skill test-integration:critique` and use
the same. Read the target at `scan_root`.

## Input

You are normally handed a `discover:stack` contract; use `inventory.test_files` and
select the records whose `kind` is `integration` or `e2e`.

You may also be handed a `discover:docs` contract. Its `requirements[]` tell you which
failure paths the project committed to handling. A test that covers only the happy path
of a documented `must` requirement is a `missing-failure-path` issue with evidence
behind it, not a matter of taste.

**Standalone invocation:** if you were not handed one, invoke `discover:stack`, handing it `--run <run_id>` and the target, and use
its output. If `discover` is unavailable, find test files yourself and say so.

You run in parallel with `/test-integration:conventions` and do not depend on it. If the census
disagrees with your own reading about which tests are integration tests, assess the
ones you believe are, and say which files you added or excluded and why — the caller
reports the disagreement rather than resolving it silently.

## Output location

Claim the draft with `runfiles.py draft [path] --run <run_id> critique.json`, which prints its path, and write
the contract there with `run_id` set to the run's id. Then check and seal it with `python3
${CLAUDE_PLUGIN_ROOT}/scripts/validate_contract.py --run <run_id> critique.json`, which prints the sealed path; on exit 1,
fix what it names in the draft and run it again. Reply with the run id, the sealed path and the
summary, not the JSON. Never write into the target repo yourself; storing the contract writes only the run
database. A run holds one `critique.json`; a second run needs a new run.

## Procedure

1. Select the integration and e2e test files. If there are none, the contract has an
   empty `assessed` list: emit it as Output location says, and say so plainly. That is a
   finding, not a failure.
2. Read each file completely. Partial reads produce wrong verdicts about mocking and
   shared state.
3. For each file, record issues using **only** the eight `type` values defined in the
   doctrine's issue vocabulary. Every issue carries `file:line` evidence and a severity.
4. Assign a verdict:
   - `sound` — no high-severity issues; the test would fail if the workflow broke.
   - `weak` — real coverage, but undermined by issues worth fixing.
   - `misleading` — would pass while the workflow it names is broken. Over-mocking the
     boundary under test and assertion-free tests land here.
5. Recommend `keep`, `repair`, `replace`, or `delete`. Reserve `delete` for tests that
   assert nothing of value and duplicate nothing worth keeping.
6. Record `systemic_issues` — patterns across three or more files. These matter more
   than individual verdicts, because they indicate the convention itself is wrong.
7. Emit the contract as Output location says, then a short prose summary leading with the
   misleading tests.

## Rules

- Read-only. Do not run tests to check whether they pass. A passing test can still be
  misleading, which is exactly what you are looking for.
- Judge against the doctrine, not against house style. Over-mocking is a defect even
  when every test in the repo does it — that is a `systemic_issue`.
- Do not propose new tests. Coverage gaps are the caller's synthesis step.

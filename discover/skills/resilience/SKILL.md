---
name: resilience
description: Assess what a system does and what an operator would see when each run-time dependency degrades or fails. Per dependency and failure mode, it states the handling found (cited), what is required, a status, and a remediation item with an expected signal. Read-only. Use when a dependency model needs a monitoring and resilience gap analysis, or before planning failure testing. Emits the discover:resilience contract and an HTML report.
argument-hint: "[path] [--ref <branch>] [--run <id>] [--synthesis <file.json>] [--exposure <synthesis.exposure.json>] [--out <file.html>]"
---

# resilience

For every run-lifecycle, non-package dependency in the `synthesis` contract and
each failure mode that applies to it, state what handling the code has (cited),
what is required, a status, and, for each `partial` and `gap`, a remediation
item with an expected signal. This is the judging layer (layer 3): scripts
gather and check evidence, you read the code and decide.

**This skill executes nothing against the target.** It reads files and the
contracts below; the only files written are the contract and the HTML report.

Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/resilience.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/resilience.example.json`
Failure modes, applicability and baseline: `${CLAUDE_PLUGIN_ROOT}/references/failure-modes.json`
Handling signatures: `${CLAUDE_PLUGIN_ROOT}/references/handling-signatures.md`
Validate the synthesis you were handed with `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py synthesis <file.json>` (exit 0 = valid).
Scripts: `${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py`, `${CLAUDE_PLUGIN_ROOT}/scripts/resilience_evidence.py`,
`${CLAUDE_PLUGIN_ROOT}/scripts/resilience_check.py`, `${CLAUDE_PLUGIN_ROOT}/scripts/resilience_report.py`

When the invoking skill asks for this contract's schema, also reply with the absolute path of `${CLAUDE_PLUGIN_ROOT}/references/contracts/resilience.schema.json`.

Run each script as `uv run --script <path> ...`; where `uv` is unavailable, `python3 <path> ...` runs the same file.
A script failure prints one `{"error": ...}` JSON object on stderr and exits 2; the checker prints one error per line on stdout and exits 1.

## Usage

    /discover:resilience [path] [--ref <branch>] [--run <id>] [--synthesis <file.json>] [--exposure <synthesis.exposure.json>] [--out <file.html>]

`--out` overrides the report location below. `--exposure` is read as a
`synthesis` document whose `required_for[]` entries name `journey:<id>`; it
only fills each finding's `journeys[]` with the journeys proven to reach the
dependency (a lower bound: unresolved or not-reached links may also be
exposed). The path to hand it is the one
`runfiles.py path [path] --run <run_id> synthesis.exposure.json` prints.

## Procedure

1. Obtain the `synthesis` contract: the `--synthesis` file, the one you were
   handed, the sealed `synthesis.json` of the run (the path
   `runfiles.py path [path] --run <run_id> synthesis.json` prints), or invoke `synthesize` by name with
   `--run <run_id>` and the target and take the `synthesis.json` path it reports: it seals
   the contract in the run, so never rewrite it from the reply. Never invoke the discovery
   skills yourself and never run another plugin's scripts by path. Validate it with
   `validate.py synthesis`.

2. Scripted scan: handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the
   `directory` and `scan_root` it prints; otherwise run
   `runfiles.py open [path] [--ref <ref>] --skill discover:resilience` and then
   `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py --run <run_id>` (skip it when
   the run already holds a scan). `<run_dir>` is that `directory` and the tree to read is its
   `scan_root`. `<scan>` below is the path `runfiles.py path [path] --run <run_id> depscan.json`
   prints. A saved index without `findings.alarm_defs` predates this skill: run the scan
   again, never read the gap as "none".

3. Build the worklist; the script prints to stdout only, so redirect it:

       python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py scratch [path] --run <run_id> --skill discover:resilience
       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/resilience_evidence.py <synthesis> <scan> [--exposure <file>] > <scratch>/worklist.json

   `<scratch>` is the directory the first command prints.

   Check the exit code; on a failure the file can be empty or partial, so fix
   the cause and re-run before judging `worklist.json`.

   It has one item per
   dependency and applicable failure mode, with the call-site `sites`, the
   correlated `scanned` records and a `floor_evidence` flag.

4. Judgment, one finding per worklist item. Read `failure-modes.json`: the
   applying conditions define the requirement, else the baseline. Cite
   `scanned` records as `source: scan`. A scan record in another file may be
   cited when an import or wrapper links it, with an assumption saying so.
   Assign `covered`, `partial` or `gap`. The checker enforces the status
   floor: `gap` is invalid when the item's `floor_evidence` is true;
   `covered` and `partial` need at least one `handling` item; `gap` and
   `not_assessable` must have none; `not_assessable` is allowed only when
   `unscanned_language` is true and there is no handling. A compose health check alone is
   `partial`: it is an orchestrator-local check, not a signal an operator
   sees. When a correlated record plainly does not concern this dependency,
   the checker still rejects `gap`; use this form: `partial`, the record
   cited with a `description` saying why it is doubtful, `confidence: low`, an
   assumption naming the finding id, and the remediation a gap would get.

5. Bounded sweep for every item with `needs_sweep`: read only the item's
   `sites` and their direct callers, within `sweep_limits`, and record the
   files read in `coverage.sweep.swept`. It holds one entry per dependency
   that needed a sweep, exactly once, even when no file was read:
   `{"dependency_id": ..., "files": [...], "truncated": true|false}`.
   Anything found is `source: llm`,
   makes the finding `confidence: low`, and gets an assumption naming the
   finding id. Nothing found: `not_assessable` when `unscanned_language` is
   true, else `gap`. A dependency cut off by the run limit is recorded
   `truncated: true`. A `gap` needs `confidence: low` and an assumption naming
   the finding id when the sweep read zero files for the dependency, or when
   `coverage.skipped` is not empty and the item's `languages` are both empty
   (its evidence is only in compose, YAML or other non-source files).
   `not_assessable` is invalid when `floor_evidence` is true.

6. Remediation for each `partial` and `gap`: `where` (`path`, `line`,
   `new_file`), the `action`, and an expected signal (`metric`, `alarm`, `log`
   or `behavior`, checkable in a test environment), with `conventions[]` cited
   to `file:line`. Follow the cited conventions for names and style.

7. Proposed modes: a mode not in `failure-modes.json` (the checker rejects a
   proposed mode that is in it) is optional, `proposed: true` with `proposed_reason`, never counted as a
   gap.

8. Copy `inputs` and `coverage` from the worklist. Each finding copies
   `id` (the worklist item id), `dependency_id`, `dependency_name`,
   `category`, `failure_mode` and `journeys` from its worklist item, and
   `requirement.source` and `requirement.conditions` too. `requirement.description` is required by
   the schema and is not in the worklist: write it from the item's
   `requirement.baseline` (or from the condition text when the source is
   `condition`). Never copy `baseline` itself; it is not a schema key. The top level also needs `contract_version`
   (`1.0.0`), and `target` and `ref` (the worklist's `target` and `ref`; the
   checker rejects any other value).
   `inputs.synthesis_sha256` is the SHA-256 of the `<synthesis>` file's bytes: pass that same file to the checker,
   and never edit the value or the file. Write
   `<run_dir>/resilience.json`, and run
   `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/resilience_check.py <resilience.json> <synthesis> <scan> [--exposure <file>]`.
   Fix the document until it exits 0. Never change a status only to satisfy
   the checker without re-reading the evidence. Exit 2 is not a contract
   error: an input is unreadable or malformed, the synthesis and scan index are
   for different targets or refs, the scan index is stale, or its `scan_root`
   is gone. Read the `{"error": ...}` line; for a stale index or missing
   `scan_root`, re-run steps 2 and 3, then check again. When the document cannot pass without changing a
   status against the evidence, stop and report the checker's lines.

9. `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/resilience_report.py <resilience.json> --synthesis <synthesis> --depscan <scan> [--exposure <file>] --out <path>`.
   The page then states that the contract passed the checker. Default path: a
   working-tree run writes `docs/resilience.html` in the target when `docs/`
   exists, otherwise `<run_dir>/resilience.html`; a `--ref` run always writes
   `<run_dir>/resilience.html`; `--out` overrides both. Then emit the contract
   and a short summary: counts by status, excluded counts, coverage limits,
   and both paths.

## Rules

- Read-only. Nothing is built, started, resolved or queried at runtime.
- Record names and locations, never a secret value: cite a callee or a
  declared name and `file:line`, and never copy argument text, command text or
  a value into the contract.
- `not_assessable` is never a gap. A `gap` means nothing was found, not that
  nothing exists.
- A category whose `coverage.categories` status is `failed` or `not-run` is
  stated as such in the summary, never read as nothing to fix.
- Consume other skills' output by contract or by name: obtain the synthesis
  from `synthesize` by name and never reach into another plugin's directory.

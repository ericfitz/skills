---
name: stack
description: Identify what a codebase is built with — languages, runtimes, package managers, build commands, and monorepo layout. Use when profiling an unfamiliar project, before test design, dependency work, or onboarding documentation. Emits the discover:stack contract.
argument-hint: "[path] [--run <id>]"
---

# stack

Identify the ecosystem of a repository and emit the `stack` contract.

This is the gate phase for downstream discovery: every other phase's search strategy
depends on knowing the ecosystem, and the inventory this phase produces is passed
forward inside its contract so no downstream phase re-runs the script.

Bundled tool: `${CLAUDE_PLUGIN_ROOT}/scripts/profile_inventory.py`
Reference: `${CLAUDE_PLUGIN_ROOT}/references/ecosystems.md`
Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/stack.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/stack.example.json`

When the invoking skill asks for this contract's schema, also reply with the absolute path of `${CLAUDE_PLUGIN_ROOT}/references/contracts/stack.schema.json`.

## Usage

    /discover:stack [path] [--run <id>]

In this file `runfiles.py` is short for `${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py`, where
`${CLAUDE_PLUGIN_ROOT}` is this plugin's install root (if it is not substituted, resolve it
from the directory holding this SKILL.md, two levels up).

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run `runfiles.py open [path] --skill discover:stack`
and use the same. `<run_dir>` below is that `directory`. Profile `scan_root`: `path`
for a working-tree run, the snapshot of the branch for a `--ref` run. This skill takes no
`--ref` itself; the ref belongs to the run.

## Output location

Emit the contract as your reply, with the run id and the sealed path. Claim the draft with
`runfiles.py draft [path] --run <run_id> stack.json`, which prints its path; write the
contract there with `run_id` set to the run's id, then validate and seal it:

    uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py stack --run <run_id>

Use `python3` in place of `uv run --script` when `uv` is unavailable. Exit 0 means valid and
sealed, and prints the sealed path; fix what it names in the draft and run it again.
Never write into the target repo yourself; storing the contract writes only the run
database. A run holds one `stack.json`; a second pass needs a new run. A sealed
`stack.json` is corrected only through
`runfiles.py revise [path] --run <run_id> stack.json`, then the same validation.

## Procedure

1. Run the inventory script:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/profile_inventory.py <scan_root>

   `--script` is required: it isolates the run from the target repo's own project
   config, which would otherwise be resolved and can fail on repos with private
   indexes or unpublished dependencies.

   If `uv` is not installed, run the same path under `python3` — this script
   declares no dependencies — and mention the fallback in your summary.

   Exit 2 means the path is unusable — stop and report that.

2. Read `coverage_confidence` and `unclassified`.
   - `high` with an empty `unclassified` — trust the census; go to step 4.
   - `high` with a non-empty `unclassified` — read those files. Anything you cannot
     account for goes in `unknowns[]` and caps `confidence` at `partial` (step 6).
   - `partial` or `low` — the script found things it could not classify. Go to step 3.

3. **Fallback reading.** Follow the order in `${CLAUDE_PLUGIN_ROOT}/references/ecosystems.md` under
   "When the script comes back low-confidence". Read the repo yourself. Correct
   or extend the script's findings; never discard them silently.

4. Determine `runtimes` and `build_commands` from the version files and build-command
   tables in `${CLAUDE_PLUGIN_ROOT}/references/ecosystems.md`. Prefer a command actually present in a
   Makefile, justfile, or CI workflow over the ecosystem default.

5. Determine `monorepo`: true when manifests appear in two or more distinct
   directories. List every such directory in `monorepo.packages` — one per `go.mod`, `package.json`, etc.;
   never collapse multiple Go modules into one. Take the `manifests` entries from the inventory.

6. Emit the contract. Set `inventory` to the script's full JSON output verbatim.
   Set `confidence` to the script's `coverage_confidence`, downgraded one level if
   your fallback reading contradicted the script, and never `high` while `unknowns[]`
   holds unexplained unclassified files.

## Rules

- Everything you could not identify goes in `unknowns[]`. Never guess a language
  from a single file.
- `primary_language` is the language with the largest share, or `null` when no
  language was recognized.
- Emit exactly one JSON object conforming to the contract, then a short prose
  summary. Nothing else.

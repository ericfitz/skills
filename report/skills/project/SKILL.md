---
name: project
description: Render the saved outputs of a run (discovery contracts, test plans, Arazzo, OpenAPI) as one offline HTML report with plain-language summaries and raw contract data one click away. Use when saved outputs need a readable report, or when another skill hands over its run id. Finds its inputs by run id; runs no discovery.
argument-hint: "[path] [--run <id>] [--title <text>] [--no-open]"
---

# project

Render the outputs of one run as a single self-contained HTML page: an overview,
the personas and access matrix, journeys, gaps, stack and topology,
dependencies, resilience, test plans and Arazzo workflows, and a
list of what was not run. Raw contract data stays one click away.

## Usage

    /report:project [path] [--run <id>] [--title <text>] [--no-open]

`path` is the project the run is for; the default is the current repo. An invoking skill
hands over `--run <id>` and the target, optionally a title and `--no-open`, and never a
file: this skill finds its inputs by run id.

In this file `runfiles.py` is short for `${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py`, where
`${CLAUDE_PLUGIN_ROOT}` is this plugin's install root (if it is not substituted, resolve it
from the directory holding this SKILL.md, two levels up).

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `run_id` it
prints as `<run_id>`. This skill cannot produce its inputs, so it never opens a run: with
no `--run` it defaults to `--run latest`, so run `runfiles.py join [path] --run latest --kind contract`
(the newest run for the target that holds a contract), use its `run_id` and say which run it used. When that
exits 2 because no run exists, tell the user to run the producing skill first, and stop.

## Inputs

Inputs are found, never handed in. Never search a repository or a temp directory for
them, never read the target's source, and never run discovery. The report reads:

- the sealed contracts of the run that the report renders: `stack.json`, `docs.json`,
  `personas.json`, `journeys.json`, `access-matrix.json`, `topology.json`,
  `synthesis.json`, `resilience.json` and
  `scenarios.json` (conventions, critique and state are not rendered);
- the chaos plan of this run in `.local/chaos/`, when there is one;
- the confirmed journeys document `docs/journeys.md` under the scan root (the snapshot for a `--ref` run), when the project has one;
- the `openapi_spec` and `arazzo_spec` files that `.local/openapi/config.yaml` names.

A contract that carries another run's id is an error (exit 2). Each contract is
validated against its schema in the contracts directory that its plugin's record in the
run names. A contract whose plugin left no record is rendered "not validated", as
happens when the run directory was gone and `join` restored only its contracts. An
`arazzo_spec` file that does not exist is listed under "Source notes", and a missing
`openapi_spec` file is exit 2.

| File name | Kind |
|---|---|
| `stack.json` | stack |
| `docs.json` | docs |
| `personas.json` | personas |
| `access-matrix.json` | access matrix |
| `journeys.json` | journeys |
| `journeys.md` (its last fenced `json` block) | journeys document |
| `topology.json` | topology |
| `synthesis.json` | dependency synthesis |
| `resilience.json` | resilience |
| `scenarios.json` | integration test scenarios |
| `chaos-plan.json` | chaos plan |
| the `arazzo_spec` file | Arazzo workflows |
| the `openapi_spec` file | OpenAPI spec |

## Output location

The report is the run's `run-report.html`; a second run replaces it in place. The script
prints its path. The page is not written into the target repository; the summaries are
stored in the run's database under `.local/runs/` (at the git top level; the main
checkout's in a linked worktree that has none).

## Summaries

The page opens each section with a plain-language summary. If
`runfiles.py path [path] --run <run_id> summaries.json` prints a path, the run holds
summaries from an earlier pass, written before any contract the run gained since: do not
reuse them. Run `runfiles.py draft [path] --run <run_id> summaries.json`; it prints the
draft path, and sealing it replaces the earlier summaries.
Ask the harness for one subagent on its smallest fast model tier (examples, not
requirements: Haiku on Claude Code through the subagent model override, GPT Luna, Gemini
Hydrogen). Hand it the draft path, the run id, the target,
`${CLAUDE_PLUGIN_ROOT}/references/contracts/summaries.schema.json`, the example at
`${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/summaries.example.json` and this
cite table. It reads copies of the run's sealed files, each printed by
`runfiles.py path [path] --run <run_id> stack.json` (and likewise for the other
files), plus the scan root's `docs/journeys.md` (the snapshot's for a `--ref` run) and the run's chaos plan under `.local/chaos/` (at the git top
level; the main checkout's in a linked worktree that has none) when they exist, and nothing else.
Tell it that `stack.json` and `synthesis.json` can each hold more
than its context does (over 3 MB), so it must never read one whole. Hand it these two commands,
which print what the summaries need and every citable id except those of packages beyond the
first 100 direct ones, and have it query anything further by id
(without `jq`, a short python3 script that selects the same keys):

    jq -c 'del(.inventory)' <stack.json>
    jq -c '{target, ref, components, assumptions,
      categories: (.inventory.categories | map_values({status, assumptions, count: (.dependencies | length)})),
      packages: [.inventory.categories.package.dependencies[]? | select(.details.direct) | .id] | unique | .[:100],
      dependencies: [.inventory.categories | del(.package)[] | .dependencies[]? | {id, name, lifecycle}],
      edges: [.graph.edges[]? | select([.from, .to] | all(startswith("package:") | not)) | {from, to, kind}],
      health: [.health[]? | {service_id, conditions: (.conditions | group_by(.kind) | map({(.[0].kind): length}) | add)}]
    }' <synthesis.json>

It writes only the draft, which is already claimed for it (it never runs `draft`), as one JSON object that carries `"run_id": "<run_id>"`, and replies when done.
Per-journey entries are for kept journeys; an entry for a trimmed journey is replaced
like an unresolved cite.

| Cite prefix | Resolves to |
|---|---|
| `journey:` | `journeys.candidates[].id` |
| `persona:` | `personas.personas[].id` |
| `cluster:` | `journeys.clusters[].id` |
| `scenario:` | `scenarios.scenarios[].id` |
| `chaos:` | `chaos-plan.scenarios[].id` |
| `workflow:` | Arazzo `workflows[].workflowId` |
| `requirement:` | `docs.requirements[].id` |
| anything else | a synthesis id: `graph.nodes[].id`, `components[].id` or a dependency id |

**No-subagent fallback:** If your harness cannot choose a model or dispatch a subagent, write the summaries draft yourself in the main session, from the saved contracts only, reading the large ones through the same two commands.

## Check

Validate the draft and seal it:

    uv run --no-config --locked --directory "${CLAUDE_PLUGIN_ROOT}/scripts" --script "${CLAUDE_PLUGIN_ROOT}/scripts/project_report.py" --cwd "$PWD" [path] --run <run_id> --check-summaries

- Exit 0: the draft is sealed; go on to Render.
- Exit 1 (the draft is missing, unreadable, not JSON, schema-invalid or not this run's;
  the errors are printed): the draft stays a draft. Dispatch once more, handing over the
  errors and the same draft path (never draft again). If it fails again, render anyway
  and say so in the reply: Render never reads a draft.
- Exit 2 (the run, an input, a schema or a spec is wrong, not the summaries): report the
  error and stop, because Render would fail the same way.

Unresolved cites need no action: the renderer replaces them and lists each one.

## Render

    uv run --no-config --locked --directory "${CLAUDE_PLUGIN_ROOT}/scripts" --script "${CLAUDE_PLUGIN_ROOT}/scripts/project_report.py" --cwd "$PWD" [path] --run <run_id> [--title <text>] [--open]

Pass `--open` unless the caller gave `--no-open`. Exit 2 means nothing was written:
report the error and do not relocate the output. When the error starts with
`unexpected`, run the same command again with `RUN_REPORT_TRACEBACK=1` to get the
traceback on stderr.

## Reply

Reply with the run id, the saved path, the browser status, which outputs were not
run, which inputs were not validated, and how many summaries were replaced. The report
embeds contract data as the run holds it.

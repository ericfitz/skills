---
name: project
description: Render the saved outputs of a run (discovery contracts, test plans, Arazzo, OpenAPI) as one offline HTML report with plain-language summaries and raw contract data one click away. Use when saved outputs need a readable report, or when another skill hands over its run id. Reads only the files it is handed; runs no discovery.
argument-hint: "--input <file> [--schema <schema>]... [--openapi <file>] [--run <id>] [--out <file.html>] [--title <text>] [--no-open]"
---

# project

Render the outputs of one run as a single self-contained HTML page: an overview,
the personas and access matrix, journeys, gaps, stack and topology,
dependencies, exposure and resilience, test plans and Arazzo workflows, and a
list of what was not run. Raw contract data stays one click away.

## Usage

    /report:project --input <file> [--schema <schema>]... [--openapi <file>] [--run <id>] [--out <file.html>] [--title <text>] [--no-open]

An invoking skill hands over the same list by name: `--run <id>`, the files, each
optionally with its schema path, plus the optional OpenAPI file, output path, title and
`--no-open`.

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory` it
prints as `<run_dir>`. This skill cannot produce its inputs, so it never opens a run: with
no `--run` it defaults to `--run latest`, so run `runfiles.py join [path] --run latest`
(the newest run for the target), use its `directory` and say which run it used. When that
exits 2 because no run exists, tell the user to run the producing skill first, and stop.

## Inputs

Inputs are explicit. Never search a repository or a temp directory for them,
never read the target's source, and never run discovery: this skill reads
only the files it was handed. `--schema` belongs to the nearest preceding
`--input`. A file without a schema is rendered and marked "not validated".
Every `--schema` path must be a readable JSON schema even when it cannot be
applied. A schema handed for an Arazzo file or an unrecognized input is not
applied, and the report lists it under "Source notes". An unreadable schema is
exit 2.

Kinds are recognized by file name, without the run id a sealed file carries
(`stack.<run_id>.json` is `stack.json`):

| File name | Kind |
|---|---|
| `stack.json` | stack |
| `docs.json` | docs |
| `personas.json` | personas |
| `access-matrix.json` | access matrix |
| `journeys.json` | journeys |
| `journeys.md`, or any other `.md` whose last fenced `json` block is a journeys contract | journeys document (last fenced `json` block) |
| `topology.json` | topology |
| `synthesis.json`, `synthesis.exposure.json` | dependency synthesis |
| `exposure.json` | exposure |
| `resilience.json` | resilience |
| `scenarios.json` | integration test scenarios |
| `chaos-plan.json` | chaos plan |
| `arazzo.yaml`, `*.arazzo.yaml` | Arazzo workflows |
| the `--openapi` file | OpenAPI spec |

Any other `.json` file is recognized by its keys; anything unrecognized is
listed in the report and skipped.

## Output location

Use the caller's `--out`. Otherwise write `run-report.html` in `<run_dir>`, the
`directory` of the run (`--run latest` when none was handed). Never write inside the
target repository.

## Summaries

The page opens each section with a plain-language summary. Ask the harness for
one subagent on its smallest fast model tier (examples, not requirements: Haiku
on Claude Code through the subagent model override, GPT Luna, Gemini
Hydrogen). Hand it the input paths,
`${CLAUDE_PLUGIN_ROOT}/references/contracts/summaries.schema.json`, the example
at `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/summaries.example.json`
and this cite table. It writes `summaries.json` beside the report output and
nothing else, reads only those files, and replies with the path. Per-journey
entries are for kept journeys; an entry for a trimmed journey is replaced like
an unresolved cite. A re-run in the same session overwrites the
`summaries.json` it wrote. If a `summaries.json` that this session did not write
already sits beside the output, never open or overwrite it (this skill reads
only the files it was handed): have the subagent write
`<report file stem>.summaries.json` instead, which is this report's own file and
may be overwritten, and say so in the reply.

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

**No-subagent fallback:** If your harness cannot choose a model or dispatch a subagent, write the summaries file yourself in the main session, from the saved contracts only.

## Check

Validate the summaries before rendering:

    uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/project_report.py" --input <file> [--schema <schema>]... [--openapi <file>] --summaries <summaries.json> --check-summaries

- Exit 0: go on to Render.
- Exit 1 (the summaries file is missing, unreadable, not JSON or
  schema-invalid; the errors are printed): dispatch once more, handing over the
  errors. If it fails again, render without `--summaries` and say so in the
  reply.
- Exit 2 (a flag, an input, a schema or the OpenAPI file is wrong, not the
  summaries): report the error and stop, because Render would fail the same way.

Unresolved cites need no action: the renderer replaces them and lists each one.

## Render

    uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/project_report.py" --input <file> [--schema <schema>]... [--openapi <file>] [--summaries <summaries.json>] --out <file.html> [--title <text>] [--open]

Pass `--open` unless the caller gave `--no-open`. Exit 2 means nothing was
written: report the error and do not relocate the output. When the error starts
with `unexpected`, run the same command again with `RUN_REPORT_TRACEBACK=1` to
get the traceback on stderr.

## Reply

Reply with the saved path, the browser status, which outputs were not run,
which inputs were unrecognized or not validated, and how many summaries were
replaced. The report embeds contract data as supplied.

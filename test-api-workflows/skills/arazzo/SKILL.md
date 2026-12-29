---
name: arazzo
description: Generate an Arazzo workflow spec (arazzo.yaml) from the confirmed customer-journeys doc, mapping each journey's steps onto real operations in the project's OpenAPI spec. Use when asked to create an Arazzo spec, generate API workflow descriptions, or turn journeys into executable workflow definitions.
---

# arazzo

Turn the confirmed journeys doc into an Arazzo 1.0 workflow description bound
to the project's OpenAPI spec.

Authoring reference: `${CLAUDE_PLUGIN_ROOT}/references/arazzo-authoring.md`

## Usage

    /test-api-workflows:arazzo [path] [--run <id>]

`path` is the project the Arazzo spec is for; the default is the current
repo. The journeys doc is `docs/journeys.md` in it, the file
`test-integration:integration-test-plan` publishes after its human gate; it
has no argument of its own.

In this file `runfiles.py` is short for
`${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py`, where `${CLAUDE_PLUGIN_ROOT}` is
this plugin's install root (if it is not substituted, resolve it from the
directory holding this SKILL.md, two levels up).

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the
`run_id` it prints as `<run_id>`; otherwise run
`runfiles.py open [path] --skill test-api-workflows:arazzo` and use the same.
The lint reads and writes files of that run by `--run <run_id>`; no path to
a generated file is ever passed.

## Preflight

Two inputs are required. When one is missing, offer to produce it now rather
than bailing out:

- **`"<local>/openapi/config.yaml"` missing** → offer to run
  `/test-api-workflows:init` in this session. Stop only if the user declines or
  cancels init. `.local/` is at the git top level; the main checkout's in a
  linked worktree that has none. Find `<local>` in the target repository
  (when `[path]` is given, put the `cd` line before the lookup, in the same
  command; the subshell keeps the `cd` from reaching later commands, which
  pass `[path]` exactly as the user gave it, from the original directory;
  write `<path>` as an absolute path with no `~`, because the `cd` quotes
  it):

      (
      cd "<path>" || exit 1   # only when path is given
      if [ "$(git rev-parse --is-inside-work-tree 2>/dev/null)" = true ]; then
        top=$(git rev-parse --show-toplevel)
        LOCAL=$top/.local
        if [ ! -d "$LOCAL" ]; then
          gitdir=$(git rev-parse --path-format=absolute --git-dir)
          common=$(git rev-parse --path-format=absolute --git-common-dir)
          main=$(dirname "$common")/.local
          bare=$(git --git-dir="$common" rev-parse --is-bare-repository 2>/dev/null)
          if [ "$gitdir" != "$common" ] && [ -d "$main" ]; then
            if [ "$(basename "$common")" = .git ] || [ "$bare" = true ]; then LOCAL=$main; fi
          fi
        fi
      elif git rev-parse --git-dir >/dev/null 2>&1; then
        echo "no work tree here ($PWD is inside .git/ or a bare repository); run from a checkout" >&2
        exit 1
      else
        LOCAL=$PWD/.local
      fi
      printf '%s\n' "$LOCAL"
      )

  If the lookup exits non-zero, stop and show its message.

  Run it once, note the absolute path it prints, and use that path literally
  as `<local>`: never write a bare `$LOCAL` in a later, separate command.

- **Journeys doc missing** (`docs/journeys.md`) → offer to run
  `/test-integration:integration-test-plan`, noting that it is a long,
  human-gated discovery workflow. Stop only if the user declines.

Read the journeys contract from the doc's fenced JSON block. If the block is
absent, fall back to the prose sections and say that you did; the fallback reads
only the per-cluster journey sections and must skip the Personas and Trimmed
journeys sections.

The block may also carry `clusters` and a `personas` contract, and a journey may
carry `status` and `persona_id`. A journeys doc without `personas`, `clusters`
or `status` (one written before those fields existed) is read exactly as before.

Read the OpenAPI spec named by `openapi_spec` and enumerate its operations
(operationId, method + path, summary, declared response codes).

## Mapping

One Arazzo workflow per kept, confirmed journey, following the authoring
reference. A candidate whose `status` is `trimmed` is skipped and never mapped:

- `workflowId` from the journey `id`, sanitized to `[A-Za-z0-9_\-]+`.
- `summary`/`description` from the journey name and narrative.
- Workflow-level `dependsOn` from the journey's `depends_on` edges.
- Steps: decompose the narrative into concrete calls and bind each to a real
  operation — `operationId` preferred, `operationPath` when the spec declares no
  ids. Chain obvious data flow with `$steps.<stepId>.outputs.<name>` (created
  ids, tokens, cursors). Default `successCriteria` is a `$statusCode` check
  against the 2xx code the spec declares for that operation.
- Every step carries a non-empty `description` saying what the call does in the
  journey; the linter warns on a step without one.
- Credentials follow the authoring reference's "Authentication" section. When
  the operation's effective `security` names an HTTP bearer or basic scheme, an
  oauth2 or openIdConnect scheme, or an apiKey scheme sent in a header, pass the
  credential as an `in: header` step parameter fed from a workflow input; never
  write a credential value into the document. An operation with no effective
  security gets no credential parameter. A scheme the reference does not map
  (apiKey in query or cookie, mutualTLS, `http` with a scheme other than bearer
  or basic such as digest, any other type) is called out at the gate for the
  user to decide. When an operation offers alternative schemes, pick one mapped
  scheme and name it at the gate.
- The skip criterion is "not API-shaped", not the persona's kind: automation
  personas (CI, integrations, API clients) are usually API-shaped and are mapped
  like any other.
- A journey that is **not API-shaped** (a CLI or UI actor with no operation to
  bind) is flagged and skipped, never force-mapped.

## Human gate

Before writing anything, present the full mapping as a table — journey →
proposed steps → operations — with unmapped steps and skipped journeys called
out explicitly. When the block has `clusters`, group the table by cluster, in
cluster order. Name the security scheme each workflow authenticates with and
the workflow input that carries its credential. The user approves, edits, or
drops entries. Nothing is emitted until they respond.

## Emission

- Write to the `arazzo_spec` path from the config (default `arazzo.yaml` at
  the repo root, the spec's recommended entry-document name).
- Writing the document changes the repository, so a discover run that scanned
  the working tree (no `--ref`) refuses its later steps. When this skill was
  handed `--run <id>`, say so at the human gate: `discover:synthesize`
  and `discover:resilience` must finish in that run first.
- Document header: `arazzo: 1.0.1`. `info` from the repo's name and version,
  with a non-empty `summary` and `description`; exactly one
  `sourceDescriptions` entry, pointing at the OpenAPI spec by relative path
  with `type: openapi`.
- If the target file already exists, summarize what would change and ask
  before overwriting.
- If a committed `apis.yaml` exists at the repo root without an Arazzo entry,
  offer to add one.

## Validation

After emission, lint the document. Validation succeeds only with zero findings
other than known auth-header noise. Severity does not matter: a warning or a
hint counts.

1. Run the lint script. It reads `openapi_spec` and `arazzo_spec` from
   `.local/openapi/config.yaml` itself, runs `vacuum`, and checks its own
   inputs:

       uv run --no-config --locked --directory "${CLAUDE_PLUGIN_ROOT}/scripts" --script "${CLAUDE_PLUGIN_ROOT}/scripts/arazzo_lint.py" --cwd "$PWD" [path] --run <run_id>

   When the repo has its own Arazzo ruleset (for example a spectral or vacuum
   ruleset file), run `vacuum lint --format json` with that ruleset yourself:
   claim the report with `runfiles.py draft [path] --run <run_id>
   arazzo.vacuum.json`, write the JSON report into the path printed, then
   `runfiles.py seal [path] --run <run_id> arazzo.vacuum.json`. The script
   then classifies that sealed report and does not run vacuum. The report
   seals once, so a `--force` rerun reads the same report: after fixing the
   document, a ruleset report needs a new run (`runfiles.py open`), the
   ruleset rerun and sealed in it, and the lint run with that run's id.

   The script always writes every classified finding to the run as
   `arazzo.lint.json` and prints its path as `findings_file`. A second lint
   in one run exits 2 until it is run again with `--force`.

   It prints one JSON summary and exits with one of:

   - **0**: no finding other than known noise. Report success.
   - **1**: `other.count` findings remain. Report `other.by_rule` and the listed
     findings (rule (`code`), severity, line, message). Only the first
     `other.listed` findings appear (the cap is `MAX_LISTED`, 20): all of them
     are in the run's `arazzo.lint.json`. Fix the ones that are defects in the
     emitted document, then run the script again with `--force`; a fix that
     would change the approved mapping goes back to the user. Never report
     success while `other.count` is above zero.
   - **3**: `vacuum` is not installed. Go to step 2.
   - **2**: the script could not lint; its one `{"error": ...}` line says why.
     Exit 2 is never success. If the line starts with `vacuum exited`, or names
     `arazzo_spec`, the document is the likely cause: fix it and rerun step 1.
     Otherwise report the error line and stop. Step 2 and step 3 do not apply to
     exit 2.

   On exit 0 or 1, report each `known_noise.groups[]` entry as one line, and do
   not list those findings one by one:

   > `<count>` `arazzo-parameter` findings are known noise: the `<header>`
   > header carries the `<scheme>` security scheme, which the OpenAPI spec
   > does not declare as a parameter.

   Known noise is an `arazzo-parameter` finding on a header that carries a
   security scheme of the step's target operation (see "Authentication" in the
   authoring reference). The script decides; never reclassify a finding by hand.
   Relay every `notes[]` entry.

   A credential header the user approved at the gate for a scheme the reference
   does not map is never known noise. Leave it in the document, report its
   findings as unclassified auth findings, and say that validation did not
   succeed for that reason. Never strip an approved auth header to get a clean
   lint.

2. Only on exit 3 (no vacuum), validate with `redocly` or `spectral` if one is
   on PATH, preferring `redocly` when both are, and report its findings as they
   are. Nothing is classified there, so success needs zero findings. Judge by
   the findings printed, never by the exit code alone. Never write a ruleset
   file anywhere.

   - `redocly lint <arazzo_spec>` uses its built-in Arazzo rules. It exits 1 on
     an error, such as an `operationId` no source description defines, and exits
     0 on a clean document. It also exits 0 when the file a `sourceDescriptions`
     entry points to is missing, silently skipping the `operationId` check
     (redocly 2.87.0), so after `redocly` also run the structural self-check of
     step 3.
   - `spectral lint <arazzo_spec>` with `--ruleset` set to the plugin's bundled
     `${CLAUDE_PLUGIN_ROOT}/references/spectral/arazzo.spectral.yaml`
     (`extends: ["spectral:arazzo"]`); spectral has no default ruleset and exits
     2 without one. It exits 0 on warnings and hints, and the ruleset does not
     check that an `operationId` exists, so after `spectral` also run the
     structural self-check of step 3.

3. Run a structural self-check (always after `redocly` or `spectral`, and on its
   own when neither is on PATH) — every referenced `operationId` resolves
   against the OpenAPI spec, every `dependsOn` names an emitted workflow, every
   referenced step output exists — and state explicitly which external validator
   ran (`redocly` or `spectral`), or that none did.

## Run report

Optional. When `report:project` is an available skill, invoke it by name,
handing it `[path] --run <run_id>` and no file: it finds this run's sealed
contracts, the confirmed `docs/journeys.md`, and the `openapi_spec` and
`arazzo_spec` files that `.local/openapi/config.yaml` names, itself. Report the
saved report path. When `report:project` is not an available skill, say: "The
run report was skipped: the `report` plugin is not installed." and end as this
skill does without it.

## Rules

- Never report the document as valid while a lint finding other than known
  auth-header noise remains.
- Exit 2 from the lint script is never success. Fallback validators apply
  only on exit 3 (vacuum absent).
- Never invent operations: a step that cannot bind to the OpenAPI spec is
  surfaced at the gate, not fabricated.
- Journeys the user removed or dropped at the gate stay out of the document.
- Never invoke another plugin's scripts by path; `/test-api-workflows:init` and
  `/test-integration:integration-test-plan` are invoked as skills.

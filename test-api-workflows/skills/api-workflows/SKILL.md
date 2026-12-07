---
name: api-workflows
description: Shortcut that produces an Arazzo workflow spec — init when no OpenAPI spec is recorded in .local/openapi/config.yaml, then arazzo. Chains existing skills only.
argument-hint: "[path] [--run <id>]"
disable-model-invocation: true
---

# api-workflows

Produce an Arazzo workflow spec in one command: record the OpenAPI spec if
needed, then generate the workflows.

## Steps

1. Invoke `test-api-workflows:init` (handing it `[path]` when given), only if `"<local>/openapi/config.yaml"` is
   missing or has no `openapi_spec`. Find `<local>` in the target repository
   (when `[path]` is given, put the `cd` line before the lookup, in the same
   command; the subshell keeps the `cd` from reaching later commands, which
   pass `[path]` exactly as the user gave it, from the original directory; write
   `<path>` as an absolute path with no `~`, because the `cd` quotes it):

       (
       cd "<path>" || exit 1   # only when path is given
       if top=$(git rev-parse --show-toplevel 2>/dev/null); then
         LOCAL=$top/.local
         if [ ! -d "$LOCAL" ]; then
           main=$(git rev-parse --path-format=absolute --git-common-dir)
           main=$(dirname "$main")/.local
           if [ -d "$main" ]; then LOCAL=$main; fi
         fi
       else
         LOCAL=$PWD/.local
       fi
       printf '%s\n' "$LOCAL"
       )

   Run it once, note the absolute path it prints, and use that path literally
   as `<local>`: never write a bare `$LOCAL` in a later, separate command.

   Otherwise say that this step was skipped.
2. Invoke `test-api-workflows:arazzo` with the same `[path]` and `--run <id>`
   when one was given. It reads the journeys doc from `docs/journeys.md`.
   Its own preflight offers apply.

## Usage

    /test-api-workflows:api-workflows [path] [--run <id>]

The bare form `/api-workflows` also works in Claude Code when no other command has
that name; Codex uses the namespaced form only.

## Rules

- Invoke every skill by name, never by script path. Each chained skill keeps
  its own confirmation gates; answer none of them for the user.
- Stop at the first step that fails or that the user declines. Report
  `Stopped at step N (<skill>): <reason>` and list what completed.
- This shortcut adds no behavior of its own: it sequences the skills above.

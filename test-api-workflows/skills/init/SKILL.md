---
name: init
description: Bootstrap OpenAPI/Arazzo spec configuration for this repo — discovers and verifies the OpenAPI spec (and any Arazzo doc), then writes .local/openapi/config.yaml. Use when setting up the test-api-workflows plugin, when .local/openapi/config.yaml is missing, or when asked to locate or record the project's OpenAPI spec.
---

# init

Bootstraps `.local/openapi/config.yaml` (machine-local, gitignored):

    openapi_spec: api/openapi.yaml   # path relative to repo root, must exist
    arazzo_spec: arazzo.yaml         # where test-api-workflows:arazzo writes/reads

## Usage

    /test-api-workflows:init [path]

`path` is the repo root to configure; the default is the git top level
containing the working directory.

## Procedure

`.local/` is the directory of that name at the git top level. When a linked
worktree has none, it is the main checkout's, whole; with neither, the top
level's is named. Find it first, in the target repository: when `path` is
given, put the `cd` line before the lookup, in the same command. The
subshell keeps the `cd` from reaching later commands, which pass `[path]`
exactly as the user gave it, from the original directory. Write `<path>` as an
absolute path with no `~`: the `cd` quotes it, so the shell will not expand
a `~`.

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
as `<local>` in every later step: never write a bare `$LOCAL` in a later,
separate command, because shell variables do not persist between commands.

1. **Idempotence.** If `"<local>/openapi/config.yaml"` already exists, print its
   contents and stop (exit 0). Point the user at editing the file directly if
   they want to change it.

2. **Discover.** Run the bundled discovery script:

       uv run python ${CLAUDE_PLUGIN_ROOT}/scripts/find_specs.py [path]

   It searches only `*.yaml`/`*.yml`/`*.json` files for strong spec markers,
   verifies every candidate — an OpenAPI one with `vacuum`, `redocly`, or
   `spectral` when one is installed (`spectral` runs with the plugin's bundled
   `${CLAUDE_PLUGIN_ROOT}/references/spectral/openapi.spectral.yaml` ruleset),
   an Arazzo one with `redocly` when installed (`vacuum` and `spectral` are not
   used there: see `VALIDATORS` in the script), a structural parse otherwise —
   and prints JSON findings, best candidates first. Do not read arbitrary repo
   files yourself looking for specs; the script is the search.

   If `"<local>/cats/config.yaml"` exists, read its spec path as an
   additional hint and verify it the same way. Never invoke the
   test-api-fuzzing plugin's scripts.

3. **Choose.** Present the findings: each candidate with its path, marker
   (e.g. `openapi-3.1.0`), validity verdict, and which validator judged it.
   Recommend the best valid OpenAPI candidate, then let the user pick one of:

   - **accept** the recommendation,
   - **type a path** to a spec file discovery missed — verify it the same way
     before accepting,
   - **cancel** the skill (write nothing, stop cleanly).

   Never finish without an existing, verified OpenAPI spec file. If discovery
   found nothing and the user has no path, cancel is the outcome — do not
   write a config pointing at nothing.

4. **Arazzo path.** If discovery found a valid Arazzo document, record its
   path as `arazzo_spec`. Otherwise default to `arazzo.yaml` at the repo
   root, the Arazzo specification's recommended entry-document name.

5. **Write.** Create `"<local>/openapi/"` (when `.local/` exists nowhere,
   the path is the top level's, which this step creates) and write
   `config.yaml` with the two keys. Ensure `.local/` is covered by the
   `.gitignore` of the checkout whose `.local/` is `<local>` (the main
   checkout's when the lookup fell back to it); append a `.local/` entry if it
   is missing. That edit, like the `apis.yaml` of step 6, changes the
   repository: a discover run that scanned the working tree (no `--ref`)
   refuses its later steps afterward, so finish that run first.

6. **Offer apis.yaml.** Offer — never assume — to also generate a committed
   `apis.yaml` at the repo root in APIs.json format, so the spec locations
   are team-visible and readable by external tooling:

       name: <project name>
       type: Index
       apis:
         - name: <project name> API
           properties:
             - type: OpenAPI
               url: <openapi_spec path>
             - type: Arazzo
               url: <arazzo_spec path>

   If the user declines, the machine-local config alone is the outcome.

## Rules

- The config file is machine-local. Do not commit `.local/` contents.
- A typed path gets the same verification as a discovered one; a candidate
  that fails verification is presented as failed, not silently accepted.
- If no validator tool is installed, say the verdicts are structural only.

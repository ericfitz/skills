---
name: profile
description: Shortcut that profiles a project end to end — runs stack, docs, personas, journeys, access-matrix and topology, saves the six contracts, then report:project to render one offline HTML report. Chains existing skills only.
argument-hint: "[path] [--run <id>] [--title <text>] [--no-open]"
disable-model-invocation: true
---

# profile

Profile a project end to end: run the six project discovery skills, save
their contracts, and render one offline HTML report.

## Steps

In this file `runfiles.py` is short for
`${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py`, where `${CLAUDE_PLUGIN_ROOT}` is
this plugin's install root (if it is not substituted, resolve it from the
directory holding this SKILL.md, two levels up).

0. Preflight and setup. Check that these `discover` skills are available:
   `discover:stack`, `discover:docs`, `discover:personas`, `discover:journeys`,
   `discover:access-matrix` and `discover:topology`. If any is not, stop and
   say: "Install the discover plugin from this marketplace, then run this
   shortcut again." Then, handed `--run <id>`, run `runfiles.py join [path]
   --run <id>`; otherwise run `runfiles.py open [path] --skill report:profile`.
   Either prints the run id and the `directory`, which is never inside the
   target repository. Every step below gets `--run <run_id>`, never a directory.
1. Invoke `discover:stack` with `[path] --run <run_id>`; it saves `stack.json`
   in the run.
2. Invoke `discover:docs` with `[path] --run <run_id>` and the stack contract;
   it saves `docs.json` in the run. This skill runs in the main session so
   that docs can dispatch its batch readers.
3. Invoke `discover:personas` with `[path] --run <run_id>` and the stack and
   docs contracts; it saves `personas.json` in the run.
4. Invoke `discover:journeys` with `[path] --run <run_id>` and the stack, docs
   and personas contracts; it saves `journeys.json` in the run. In the final
   message, say that the journeys are unconfirmed candidates.
5. Invoke `discover:access-matrix` with `[path] --run <run_id>` and the stack,
   docs, personas and journeys contracts (the files in the run), so it does not
   run stack or docs again and overwrite `stack.json` or `docs.json`. It saves
   `access-matrix.json` in the run.
6. Invoke `discover:topology` with `[path] --run <run_id>` and the stack
   contract from step 1, so it does not run stack again and overwrite
   `stack.json`. It saves `topology.json` in the run.
7. Invoke `report:project` with `[path] --run <run_id>` and `[--title <text>]
   [--no-open]`. It finds the six saved files and their schemas by the run id.
   Report the run id and the report path.

## Usage

    /report:profile [path] [--run <id>] [--title <text>] [--no-open]

The bare form `/profile` also works in Claude Code when no other command has
that name; Codex uses the namespaced form only.

## Rules

- This shortcut chains `discover` skills and `report:project`; it needs the
  `discover` plugin.
- Invoke every skill by name, never by script path. Each chained skill keeps
  its own confirmation gates; answer none of them for the user.
- Stop at the first step that fails or that the user declines. Report
  `Stopped at step N (<skill>): <reason>` and list what completed.
- This shortcut adds no behavior of its own: it sequences the skills above.

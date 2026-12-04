---
name: project-profile
description: Shortcut that profiles a project end to end — runs stack, docs, personas, journeys, access-matrix and topology, saves the six contracts, then project-report to render one offline HTML report. Chains existing skills only.
argument-hint: "[path] [--out <file.html>] [--title <text>] [--no-open]"
disable-model-invocation: true
---

# project-profile

Profile a project end to end: run the six project discovery skills, save
their contracts, and render one offline HTML report.

## Steps

0. Setup. Create the artifact directory with
   `mktemp -d "${TMPDIR:-/tmp}/project-profile-XXXXXX"`. It is never inside
   the target repository, and it is the run dir for the steps below.
1. Invoke `discover:stack` with `[path]`, giving it the artifact directory as
   its run dir; it saves `stack.json` there.
2. Invoke `discover:docs` with `[path]` and the stack contract, giving it the
   artifact directory as its run dir; it saves `docs.json` there. This skill
   runs in the main session so that docs can dispatch its batch readers.
3. Invoke `discover:personas` with `[path]` and the stack and docs contracts,
   giving it the artifact directory as its run dir; it saves `personas.json`
   there.
4. Invoke `discover:journeys` with `[path]` and the stack, docs and personas
   contracts, giving it the artifact directory as its run dir; it saves
   `journeys.json` there. In the final message, say that the journeys are
   unconfirmed candidates.
5. Invoke `discover:access-matrix` with `[path]` and the stack, docs, personas and
   journeys contracts (the files in the artifact directory), so it does not run
   stack or docs again and overwrite `stack.json` or `docs.json`. Give it the
   artifact directory as its run dir; it saves `access-matrix.json` there.
6. Invoke `discover:topology` with `[path]` and the stack contract from step 1,
   so it does not run stack again and overwrite `stack.json`. Give it the
   artifact directory as its run dir; it saves `topology.json` there.
7. Invoke `discover:project-report` with `<artifact_dir> [--out <file.html>]
   [--title <text>] [--no-open]`. Report both the artifact directory and the
   report path.

## Usage

    /discover:project-profile [path] [--out <file.html>] [--title <text>] [--no-open]

The bare form `/project-profile` also works in Claude Code when no other command has
that name; Codex uses the namespaced form only.

## Rules

- Invoke every skill by name, never by script path. Each chained skill keeps
  its own confirmation gates; answer none of them for the user.
- Stop at the first step that fails or that the user declines. Report
  `Stopped at step N (<skill>): <reason>` and list what completed.
- This shortcut adds no behavior of its own: it sequences the skills above.

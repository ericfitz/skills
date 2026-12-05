---
name: profile
description: Shortcut that profiles a project end to end — runs stack, docs, personas, journeys, access-matrix and topology, saves the six contracts, then report:project to render one offline HTML report. Chains existing skills only.
argument-hint: "[path] [--out <file.html>] [--title <text>] [--no-open]"
disable-model-invocation: true
---

# profile

Profile a project end to end: run the six project discovery skills, save
their contracts, and render one offline HTML report.

## Steps

0. Preflight and setup. Check that these `discover` skills are available:
   `discover:stack`, `discover:docs`, `discover:personas`, `discover:journeys`,
   `discover:access-matrix` and `discover:topology`. If any is not, stop and
   say: "Install the discover plugin from this marketplace, then run this
   shortcut again." Then create the artifact directory with
   `mktemp -d "${TMPDIR:-/tmp}/report-profile-XXXXXX"`. It is never inside the
   target repository, and it is the run dir for the steps below.
1. Invoke `discover:stack` with `[path]`, giving it the artifact directory as
   its run dir; it saves `stack.json` there. Also ask it for the contract's
   schema path.
2. Invoke `discover:docs` with `[path]` and the stack contract, giving it the
   artifact directory as its run dir; it saves `docs.json` there. Also ask it
   for the contract's schema path. This skill runs in the main session so that
   docs can dispatch its batch readers.
3. Invoke `discover:personas` with `[path]` and the stack and docs contracts,
   giving it the artifact directory as its run dir; it saves `personas.json`
   there. Also ask it for the contract's schema path.
4. Invoke `discover:journeys` with `[path]` and the stack, docs and personas
   contracts, giving it the artifact directory as its run dir; it saves
   `journeys.json` there. Also ask it for the contract's schema path. In the
   final message, say that the journeys are unconfirmed candidates.
5. Invoke `discover:access-matrix` with `[path]` and the stack, docs, personas
   and journeys contracts (the files in the artifact directory), so it does not
   run stack or docs again and overwrite `stack.json` or `docs.json`. Give it
   the artifact directory as its run dir; it saves `access-matrix.json` there.
   Also ask it for the contract's schema path.
6. Invoke `discover:topology` with `[path]` and the stack contract from step 1,
   so it does not run stack again and overwrite `stack.json`. Give it the
   artifact directory as its run dir; it saves `topology.json` there. Also ask
   it for the contract's schema path.
7. Invoke `report:project` with the six saved files, each with its reported
   schema path (`--input <file> --schema <schema>`), the artifact directory as
   the run directory, and `[--out <file.html>] [--title <text>] [--no-open]`.
   Report both the artifact directory and the report path.

## Usage

    /report:profile [path] [--out <file.html>] [--title <text>] [--no-open]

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

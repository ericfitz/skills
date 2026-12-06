---
name: profile
description: Shortcut that profiles a project end to end — runs stack, docs, personas, journeys, access-matrix and topology, saves the six contracts, then report:project to render one offline HTML report. Chains existing skills only.
argument-hint: "[path] [--run <id>] [--out <file.html>] [--title <text>] [--no-open]"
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
   shortcut again." Then, handed `--run <id>`, run `runfiles.py join [path]
   --run <id>`; otherwise run `runfiles.py open [path] --skill report:profile`.
   Either prints the run id and the `directory`, which is never inside the
   target repository. Every step below gets `--run <run_id>`, never a directory.
1. Invoke `discover:stack` with `[path] --run <run_id>`; it saves `stack.json`
   in the run. Also ask it for the contract's schema path.
2. Invoke `discover:docs` with `[path] --run <run_id>` and the stack contract;
   it saves `docs.json` in the run. Also ask it for the contract's schema path.
   This skill runs in the main session so that docs can dispatch its batch
   readers.
3. Invoke `discover:personas` with `[path] --run <run_id>` and the stack and
   docs contracts; it saves `personas.json` in the run. Also ask it for the
   contract's schema path.
4. Invoke `discover:journeys` with `[path] --run <run_id>` and the stack, docs
   and personas contracts; it saves `journeys.json` in the run. Also ask it for
   the contract's schema path. In the final message, say that the journeys are
   unconfirmed candidates.
5. Invoke `discover:access-matrix` with `[path] --run <run_id>` and the stack,
   docs, personas and journeys contracts (the files in the run), so it does not
   run stack or docs again and overwrite `stack.json` or `docs.json`. It saves
   `access-matrix.json` in the run. Also ask it for the contract's schema path.
6. Invoke `discover:topology` with `[path] --run <run_id>` and the stack
   contract from step 1, so it does not run stack again and overwrite
   `stack.json`. It saves `topology.json` in the run. Also ask it for the
   contract's schema path.
7. Invoke `report:project` with `--run <run_id>` and the six saved files, each
   with its reported schema path (`--input <file> --schema <schema>`; the
   `stack.json` file is the path `runfiles.py path [path] --run <run_id>
   stack.json` prints, the `topology.json` file the path `runfiles.py path
   [path] --run <run_id> topology.json` prints, and each other file is
   `<run_dir>/<file name>` under the run's `directory`), and `[--out
   <file.html>] [--title <text>] [--no-open]`. Report the run id and the
   report path.

## Usage

    /report:profile [path] [--run <id>] [--out <file.html>] [--title <text>] [--no-open]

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

# Run database: a run's contracts in one durable SQLite file

Design spec for [#211](https://github.com/ericfitz/skills/issues/211). Date: 2026-12-28. Status: draft.
Decisions labeled **(Eric)** were made by the user on 2026-12-28; everything else is the author's call.

## Intent

A run's contracts are JSON files in the system temp directory. A reboot can clear them, only the five newest runs are
sure to be kept, and a question that spans contracts needs a script. After this change they are in one SQLite file in
the analyzed repository, which lasts, and which any SQLite tool can query.

Use case: Eric, solo, running the discovery skills on his own repositories. The next users of the database are the call
graph (#213) and then #204.

## Decisions (Eric)

1. All run contracts move to SQLite, one database per run.
2. Contracts are stored as JSON documents, with SQL views over them. Relational tables are a later step (#212).
3. The database is in the analyzed repository: `.local/runs/`.
4. Order: this, then the call graph (#213), then #204, which is parked.

## Goals

- A sealed contract survives a reboot and can be used by a later session with `--run <id>` or `--run latest`.
- Dependencies, edges, health conditions, findings and handling can be queried with plain SQL.
- The checks that decide what may be sealed do not change.

## Non-goals and anti-goals

- No relational tables for contract fields (#212), no call graph tables (#213).
- No conversion of existing runs: they were temporary. The analysis is run again.
- No contract's content or schema changes.
- Anti-goal: a contract that lives in two places that can disagree. The database is the only source; any JSON file made
  from it is a copy that no script reads back.

## Approaches

1. **Documents plus views. Chosen (Eric).** Almost all reads and writes already go through `scripts/runfiles.py`, so the
   change is mostly there. Gives up constraints on individual fields inside the database; the JSON schemas check those
   before anything is stored.
2. **Relational tables.** Constraints in the database, but about 20 schemas, their validators and the scripts of four
   plugins that read contracts are rewritten. Backlog, #212.
3. **SQLite for the call graph only.** Smallest, but questions that join calls with dependencies would still need a
   script, and contracts would stay temporary.

For the location, a directory under the home folder was the alternative: nothing would be written into the target, but
it is a new kind of location and needs a rule for naming repositories. ADR-0004 already puts data that is used long
after its run in `.local/`.

## Design

### What moves

A table row of `runfiles.py` is **stored** when its key ends in `.json`, its home is `run` and its kind is not `tool`.
That is every contract and index of a run, `depscan.json`, `ids.json`, `profile.json`, `arazzo.lint.json` and
`summaries.json` included. One function decides this; there is no list to maintain.

These stay files where they are today: tool output (`syft.json`, `arazzo.vacuum.json`), HTML, Markdown and text files,
drafts, scratch, `--ref` snapshots, chaos plans (people fill them in after the run) and fuzzing results.

### The file

`<local_dir(target, "runs")>/run.<run_id>.db`, mode 0600, in a directory of mode 0700. `local_dir` is the existing rule,
so a linked worktree with no `.local/` uses the main checkout's.

- It is created when the first document of the run is stored, not when the run is opened. `localization`,
  `dependencies` and `test-api-fuzzing` open runs only for scratch, and must not leave a database behind.
- Creation is atomic: it is built under a temporary name beside the final one and linked into place. The loser of a race
  uses the winner's file.
- When git does not ignore the file, creation prints one note on stderr, as `chaos-plan` does today. Nothing edits
  `.gitignore`.
- Default rollback journal, not WAL, so between writes the database is one file. Writers wait up to 10 seconds for each
  other, then fail with an error that says so.

### Tables

    PRAGMA user_version = 1          -- the version of the tables and views
    run(run_id, target, ref_name, ref_commit, started_at, opened_by)      -- one row
    documents(key PRIMARY KEY, kind, owner, stored_at, body)              -- body is the JSON text

`run` holds what the manifest in the run directory holds. A `user_version` the resolver does not know is refused with
"update the plugin or start a new run".

### Views, version 1

They read only `synthesis.json` and `resilience.json`; a view over a document the run lacks is empty.

| View | Columns |
|---|---|
| `components` | `id`, `name`, `role` |
| `dependencies` | `id`, `category`, `name`, `lifecycle`, `details` (JSON) |
| `evidence` | `subject_id` (a component or a dependency), `cite` (`file:line`) |
| `edges` | `from_id`, `to_id`, `kind`, `lifecycle` |
| `health_conditions` | `service_id`, `kind`, `subject_id`, `expected_value` |
| `findings` | `id`, `dependency_id`, `failure_mode`, `status`, `confidence`, `proposed` |
| `handling` | `finding_id`, `kind`, `cite`, `source`, `description` |

`discover/references/contracts/run-database.md` documents the tables, the views and three worked queries. It is the
contract other plugins and people rely on. Other fields are reached with SQLite's JSON functions on `documents.body`.
Checked: the SQLite of the stock macOS Python 3.9, the oldest interpreter the scripts support, has `json_each`.

### Resolver behavior

The names and refusals that callers know stay; what is behind them changes for stored keys.

- **`seal`, `write_json`**: the same checks, then one transaction that takes the write lock, refuses when a document
  derived from this one is stored (the freeze rule), and inserts. An existing key is refused, or replaced where it is
  today (`--force`, renderings). `seal` then deletes the draft.
- **`read_json`**: reads the document and checks its `run_id`, as today.
- **`is_sealed(run, key)`**: new, for every key. It replaces the `sealed_path(run, key).exists()` checks in scripts.
- **`sealed_path(run, key)`**: refuses a stored key, so a missed caller fails loudly instead of finding no file.
- **`export(run, key)`**: new. Writes the document to the run directory under the sealed name it has today, mode 0400,
  replacing an earlier copy, and returns the path. The `path`, `seal` and script commands that print a contract's path
  print this one. Skill steps that read a contract from a printed path therefore do not change.
- **`unseal(run, key)`**: new, only for `chaos_plan.py`, which today deletes the profile it sealed when the plan cannot
  be written.
- **`open`, `join`** also print `database`: its path, or null while the run has none.

`LAYOUT` becomes 2, so runs made before the change are refused or skipped by the existing rule for another layout.

### Runs after a reboot

The run directory in the system temp directory is still where drafts, scratch, copies and reports are. When it is gone:

- `join <target> --run <id>` finds the database in the target's `.local/runs/`, and creates the run directory and its
  manifest again from the `run` row. Every skill joins first, so scripts that only take `--run <id>` work after it.
- `join --run latest` considers the runs in the temp directory and the databases in `.local/runs/` together, newest
  first, with the same conditions (target, ref, `--need`, `--lacks`, `--kind`).
- Drafts, reports and raw tool output are gone; sealed contracts are not. A report is generated again from them.
- A `--ref` run's snapshot is gone. Contracts can be read; a step that must read the source stops with its existing
  "scan root is gone, start a new run" error. A working-tree run keeps its existing check that the files have not changed.
- `report:project` finds a contract's schema through a record in the run directory that the producing plugin writes. When
  that is gone, the page says "not validated" for that contract, as it does today for a plugin that left no record.

### Retention

When a database is created, databases in the same `.local/runs/` beyond the five newest are deleted, except any changed
within 24 hours: today's numbers, counted per repository, linked worktrees that share the directory included. Failure to
delete is reported and never fails the run. Only files named `run.<run_id>.db` are touched. The rule for run directories
in the temp directory does not change.

### State

- **Second run:** a new run id and a new file. Sealing the same key twice in one run is refused, as today.
- **Overlapping:** the skills of one run store documents at the same time; SQLite serializes them, and the freeze check
  and the insert are one transaction.
- **After a crash:** a transaction is stored whole or not at all, and SQLite rolls back a leftover journal on the next
  open. A temporary file from a crashed creation is removed by a later creation once it is older than 24 hours. A crash
  between storing a document and deleting its draft leaves a draft that nothing reads; the key counts as sealed.

### Trust

Databases are read with `PRAGMA trusted_schema = OFF`. The resolver opens only a regular file, never a symlink, queries
only the two tables, never the views, and refuses a file whose `run` row names another run or target. As today, no
contract holds a secret value, so the database holds none.

## What else changes

- Scripts that use `sealed_path` or read a sealed file directly, in `discover`, `test-integration`, `report` and
  `test-api-workflows`. All copies of `runfiles.py` are regenerated.
- Text that says nothing is written into the target (`discover:resilience`, `dependency-report`, `report:project`,
  `running-discovery.md`, `docs/ARCHITECTURE.md`): discovery now writes `.local/runs/`, and nothing else new.
- ADR-0005 records the decisions above and what they replace in ADR-0004: where contracts live (call 1), and how run
  files are read (call 3). Run ids, pairing by run and "no caller-chosen paths" stand.
- Contract and plugin versions do not change until Eric declares a release.

## Tests

Existing resolver, pipeline and contract tests move to the new storage and keep what they assert. New tests: two
processes storing at once; the freeze rule; join after the run directory is deleted, by id and by `latest`; retention;
creation refused for a symlink; the views and the worked queries against the example contracts; the stock Python 3.9.

## Defaults I chose

- Retention stays five runs and 24 hours, now counted per repository.
- No database for a run that stores no contract.
- `summaries.json` and `arazzo.lint.json` move too, because one rule is simpler than exceptions.
- Printed contract paths are read-only copies; editing one has no effect.
- No query command: `sqlite3` or any SQLite tool opens the file that `join` prints.

## Done when

- No script outside `runfiles.py` builds or opens a path to a stored contract.
- A `dependency-model --html` run on this repository, followed by deleting its run directory, can be joined by `latest`
  and rendered again.
- The five CI checks pass.

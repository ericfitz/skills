# Run database: a run's contracts in one durable SQLite file

Design spec for [#211](https://github.com/ericfitz/skills/issues/211). Date: 2026-12-28. Status: approved by Eric, 2026-12-28.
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

`<local_dir(target, "runs")>/run.<run_id>.db`, mode 0600. `local_dir` is the existing rule, so a linked worktree with
no `.local/` uses the main checkout's.

- It is created when the first document of the run is stored, not when the run is opened. `localization`,
  `dependencies` and `test-api-fuzzing` open runs only for scratch, and must not leave a database behind.
- The tables, the views and the manifest are created in the same transaction as the first document. A file with no
  tables counts as no database yet, so a crash leaves nothing that needs cleaning up.
- When git does not ignore the file, creation prints one note on stderr. The check exists twice today (`chaos_plan.py`,
  `cats_tool.py`); it moves into `runfiles.py` and all three use it. Nothing edits `.gitignore`.
- Default rollback journal, not WAL, so between writes the database is one file. Writers wait up to 10 seconds for each
  other, then fail with an error that says so.
- `shortcut: databases are never deleted; add retention when .local/runs grows too large`.

### Contents

    PRAGMA user_version = 2                -- the resolver's LAYOUT, which moves from 1 to 2
    documents(key PRIMARY KEY, body)       -- body is the JSON text

The run's manifest is stored as one more document, `run.json`. Another `user_version` is refused with "update the plugin
or start a new run". Runs made before this change have layout 1, so the existing rule refuses or skips them. Adding a
table or a view later does not change the number; changing or removing one does.

### Views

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

`discover/references/contracts/run-database.md` documents the table, the views and three worked queries, one of which
joins edges to component names. It is the contract other plugins and people rely on. Other fields are reached with
SQLite's JSON functions on `documents.body`. Checked: the SQLite of the stock macOS Python 3.9, the oldest interpreter
the scripts support, has `json_each`.

### Resolver behavior

The names and refusals that callers know stay; what is behind them changes for stored keys.

- **Storing** (`seal`, `write_json`): the checks of today, then the document is stored in one transaction. An existing
  key is refused, or replaced where it is today (`--force`, renderings). `seal` then deletes the draft.
- **Copies:** each store also writes the document to the run directory under the name it has today, mode 0400. `join`
  and the `path` command write any copy that is missing. Skill steps that open a contract in the run directory, by a
  printed path or by name, therefore do not change. No script reads a copy back.
- **`read_json`** reads the document from the database and checks its `run_id`, as today.
- **`is_sealed(run, key)`** is new, for every key, and replaces the `sealed_path(run, key).exists()` checks in scripts.
  `sealed_path` still names the file, for printing.
- **`revise`** is new, a function and a command: it writes the stored document to a draft and prints the draft's path.
  Sealing that draft runs the same validator and replaces the document. It is needed because two skills edit a sealed
  file in place today: `synthesize` corrects ids in the envelopes, and `journeys` adds a persona to `personas.json`.
  Their steps change to revise, edit, seal. `validate.py` and the other checkers take a draft before a stored document.
- **The freeze rule** (a document cannot change once another was derived from it) applies where it does today, and to
  `revise` and the sealing of a revision. An existing chaos plan still freezes what it was built from; the plan is a
  file, so for `profile.json`, `resilience.json` and `synthesis.json` that part of the check is not in the transaction.
- Two scripts delete a sealed file today, and stop doing so. `chaos_plan.py` keeps the stored profile when the plan
  cannot be written; the next attempt omits `--profile`, as its error already says. `arazzo_lint.py` keeps the earlier
  findings when a `--force` run fails; it exits 2 and prints no findings path.
- **`join`** also prints `database`: its path, or null while the run has none.

### Runs after a reboot

The run directory in the system temp directory is still where drafts, scratch, copies and reports are. When it is gone:

- `join <target> --run <id>` finds the database in the target's `.local/runs/` and creates the run directory, the
  manifest and the copies again. Every skill joins first, so scripts that only take `--run <id>` work after it.
- `join --run latest` goes through the run ids of both places together, newest first, with the same conditions (target,
  ref, `--need`, `--lacks`, `--kind`).
- Drafts, reports and raw tool output are gone; sealed contracts are not. A report is generated again from them.
- A `--ref` run's snapshot is gone and is not restored. Its contracts can be read, but a step that reads the source
  fails because the scan root is missing, and needs a new run. A working-tree run keeps its existing check that the
  files have not changed.
- `report:project` finds a contract's schema through a record in the run directory that the producing plugin writes. When
  that is gone, the page says "not validated" for that contract, as it does today for a plugin that left no record.

The rule that deletes old run directories from the temp directory does not change.

### State

- **Second run:** a new run id and a new file. Sealing the same key twice in one run is refused, except as a revision.
- **Overlapping:** the skills of one run store documents at the same time; SQLite serializes them, the first included.
- **After a crash:** a document is stored whole or not at all, and SQLite rolls back a leftover journal on the next open.
  A crash between storing a document and deleting its draft leaves a draft with the same content; sealing it again
  changes nothing.

### Trust

A cloned repository could carry a planted database. Databases are opened with `PRAGMA trusted_schema = OFF`; the resolver
opens only a regular file, never a symlink, queries only the `documents` table, never the views, and refuses a file whose
manifest names another run or target. A document's `run_id` is checked on every read. As today, no contract holds a
secret value, so the database holds none.

## What else changes

- Scripts that check for or read a sealed file directly, in `discover`, `test-integration`, `report` and
  `test-api-workflows`. All copies of `runfiles.py` are regenerated.
- The steps of `synthesize` and `journeys` that edit a sealed contract.
- Text that says nothing is written into the target (`discover:resilience`, `dependency-report`, `report:project`,
  `running-discovery.md`, `docs/ARCHITECTURE.md`): discovery now writes `.local/runs/`, and nothing else new.
- ADR-0005 records the decisions above and what they replace in ADR-0004: where contracts live and how long they are
  kept (call 1 and its consequences), and how run files are read (call 3). Run ids, pairing by run and "no caller-chosen
  paths" stand.
- Contract and plugin versions do not change until Eric declares a release.

## Tests

Existing resolver, pipeline and contract tests move to the new storage and keep what they assert, except the two that pin
the deletions above. New tests: two processes storing at once in a run with no database yet; revise, and its refusal once
a derived document exists; join after the run directory is deleted, by id and by `latest`; a symlink refused; the views
and the worked queries against the example contracts; the stock Python 3.9.

## Defaults I chose

- Databases are never deleted automatically.
- No database for a run that stores no contract.
- `summaries.json` and `arazzo.lint.json` move too, because one rule is simpler than exceptions.
- Files in the run directory are read-only copies; changing a stored contract takes `revise`.
- No query command: `sqlite3` or any SQLite tool opens the file that `join` prints.

## Done when

- No script outside `runfiles.py` reads a stored contract, or decides that one exists, from a file.
- A `dependency-model --html` run on this repository, followed by deleting its run directory, can be joined by `latest`
  and rendered again.
- The five CI checks pass.

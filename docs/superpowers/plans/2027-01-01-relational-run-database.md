# Relational run database: implementation plan

Spec: `docs/superpowers/specs/2027-01-01-relational-run-database-design.md` (#212). Branch: `feat/relational-run-db`.

## Global Constraints

- The spec decides. A gap in it is reported, not guessed.
- Standard library only, and Python 3.9 syntax, in `runfiles.py` and `runtables.py` (`tests/test_runfiles_python_floor.py`).
- Any refusal is a `RunFilesError` that names the run, the key and the JSON path, and says what to do.
- No contract schema and no version number changes. No tests for the generator's own check mode beyond what exists.
- Names in the database: a key's stem, then the path, joined with `_`; `-` becomes `_`; every identifier is quoted.
- One full pytest run at a time on this machine.
- Done gate: the five commands of CLAUDE.md, "Exit criteria".

## Task 1: shapes and the loader

Files: `scripts/runtables.py` (new), `scripts/runshapes.json` (generated), `scripts/run-schemas/*.schema.json` (new, six),
`scripts/gen_runfiles.py`, the plugin copies, `scripts/verify-marketplace.sh` (`SCRIPTS`), `tests/test_runtables.py` (new).

- `gen_runfiles.py` builds the shapes from the schema each `runfiles.TABLE` row names (found under
  `<owner plugin>/references/contracts/`) or from `scripts/run-schemas/<stem>.schema.json`, and copies three files instead of
  one. An envelope's shape has only its own category. The `$ref` merge has the semantics of
  `discover/scripts/validate.py:resolve_refs`; reuse it by import. Foreign keys are a literal list in `runtables.py`.
- `runtables.py`:
  - `SCHEMA`: every CREATE statement (contract tables, indexes), made from the shapes at import.
  - `load(db, key, document)`: checks the document against its shape and inserts it; replaces a stored one.
  - `rebuild(db, key) -> dict | None`: the document in schema order, None when its root table is empty.
  - `has(db, key) -> bool`, and `dangling(db) -> str | None`: the first foreign key violation in words.
  - A misfit raises `ValueError` with the JSON path; `runfiles.py` turns it into its own error.
- The six hand-written schemas are derived from the code that writes each file: `depscanlib/` (every finding record,
  optional fields included: `mechanism`, `path_class`, `block_start`...), `idmap.py`, `imagescan.py`,
  `chaoslib/inputs.py:read_profile`, `arazzo_lint.py:_detail`, `runfiles.py:open_run`.
- Confirm each foreign key row, for dangling references and for duplicate ids, against the script that writes or checks
  it. Drop one that is not enforced, and report it with file:line.

Tests: every example contract rebuilt equal (nullable missing fields as null); each index as its script produces it from a
fixture repository; missing list against empty list; an unknown field refused with its path; a dangling key reported;
every CREATE statement runs on an empty database with no duplicate name.

## Task 2: the resolver stores tables

Files: `scripts/runfiles.py` and copies, `tests/runfiles_fixtures.py`, the tests that touch `documents`.

- `LAYOUT = 3`. Drop `_DOCUMENTS`, `_DOCUMENTED`, `_TABLES` creation in `_store`, and `_body`'s text handling.
- `_make_schema(db)` makes the contract tables, the call graph's tables, the indexes and the views. `_create_tables` calls
  it, then loads `run.json` and sets `user_version`. The in-memory reference database calls the same function.
- `_check_database`: `user_version`, then the set of `(type, name, sql)` in `sqlite_master` against the same set read once
  from an in-memory database this plugin built (cached), then the manifest.
- Views have the same names and columns, over the tables. `dependencies.details` stays a JSON object with the same keys.
- `_store`: `old` is the rebuilt stored document; load; `new` is the rebuilt result; `changes` is `old` existing and
  differing from `new`. Then the frozen and taken refusals, `dangling` and the size check, all before the copy, which is
  written from `new`. Foreign keys are turned on in `_database`.
- `is_unchanged`: the stored document equals the parsed draft. No separate normalizer: a draft that omits a nullable field
  counts as changed, which only runs the checks again.
- `read_tables` gives None when `call-graph.json` is not stored.
- A script that writes a field its schema lacks: when nothing reads the field, remove it from the producer and list it in
  the report; when something reads it, stop and report.
- Fixtures: `complete(key, partial)` adds the required fields of the shape, and never invents list items or ids. `install`
  uses it, and so do the tests that call `write_json` with a throwaway document; one that needs two versions changes a
  real field.
- `plant(run, key, document)` takes a dict and loads it with foreign keys on. `plant(run, key, None)` deletes only the root
  row with foreign keys off, for tests that only read afterwards. `foreign` passes the other run's document.
  `World.replace_bytes` goes.
- Tests keep what they assert. A test of a state the tables cannot hold (malformed JSON, CRLF, not UTF-8, a wrong type, a
  missing required field, nesting, a planted view) is deleted, or calls the function directly when that function also
  takes unsealed input. One test covers that any schema difference is refused. List each deleted test in the report, and
  each reader guard that became unreachable; the guards stay in this change.
- Measure one `runfiles.py join` before and after.

## Task 3: documents

Files: `discover/references/contracts/run-database.md`, `docs/adr/0006-relational-run-database.md`, a pointer in ADR-0005,
`docs/ARCHITECTURE.md`, `CLAUDE.md` (generator section), `README.md` and skill text that mention documents in the
database, tests that pin those texts.

- `run-database.md`: the mapping rules, how to list the tables, layout 3, the version consequence, the unchanged views and
  queries, and how to replace a query on `documents.body`.
- ADR-0006: Eric's decision labeled as his (generated tables, 2027-01-01), the design calls, what it replaces in ADR-0005.

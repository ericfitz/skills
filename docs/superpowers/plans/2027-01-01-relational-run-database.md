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
- `_create_tables` makes `runtables.SCHEMA`, the call graph's tables and indexes, the views, and loads `run.json`.
- `_check_database`: `user_version`, then the set of `(type, name, sql)` in `sqlite_master` against the same set read once
  from an in-memory database this plugin built (cached), then the manifest.
- Views have the same names and columns, over the tables. `dependencies.details` stays a JSON object with the same keys.
- `_store`: load, `dangling` and the size check, all before the copy is written. Foreign keys are turned on in `_database`.
- `read_tables` gives None when `call-graph.json` is not stored.
- Comparison of documents (`is_unchanged`, `changes` in `_store`) is on the parsed, normalized document.
- Producers and readers in the plugins that fail now are fixed at the cause: a field a script writes that its schema lacks is
  reported, not silently dropped.
- Tests keep what they assert. `install` completes a partial document from the shape, so that tests do not each repeat
  required fields. Tests of states that can no longer exist (a body that is not text, a planted view under a name) are
  replaced by one test that any schema difference is refused, or deleted; list each deleted test in the report.

## Task 3: documents

Files: `discover/references/contracts/run-database.md`, `docs/adr/0006-relational-run-database.md`, a pointer in ADR-0005,
`docs/ARCHITECTURE.md`, `CLAUDE.md` (generator section), `README.md` and skill text that mention documents in the
database, tests that pin those texts.

- `run-database.md`: the mapping rules, how to list the tables, layout 3, the version consequence, the unchanged views and
  queries, and how to replace a query on `documents.body`.
- ADR-0006: Eric's decision labeled as his (generated tables, 2027-01-01), the design calls, what it replaces in ADR-0005.

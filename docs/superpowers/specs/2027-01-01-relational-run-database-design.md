# Relational run database: contract fields as tables

Design spec for [#212](https://github.com/ericfitz/skills/issues/212). Date: 2027-01-01. Status: table design chosen by
Eric, 2027-01-01; he waived the review of this document. Decisions labeled **(Eric)** are his; the rest are the author's.

## Intent

Since #211 a run's contracts are JSON documents in one SQLite file, with seven views over two of them. After this change
the fields are columns and child tables, so SQLite holds the structure, every contract can be queried with plain SQL, and
references between records are foreign keys.

Use case: Eric, solo, running the discovery skills on his own repositories and querying their runs.

## Decisions (Eric, 2027-01-01)

1. Tables are **generated from the JSON schemas** by one generic loader: one table per list of objects, typed columns,
   enum checks and parent keys. Links between records are a short hand-written list of foreign keys. The alternatives
   were hand-written tables per contract, and tables for `synthesis.json` and `resilience.json` only.
2. No approval gate on this document; a complexity review runs on it.
3. It lands on `main` when the checks pass and no review blocks.

## Goals

- No JSON document is stored. Every stored key (`runfiles.is_stored`) is in tables, `run.json` included.
- `read_json` returns a document equal to the one stored, with one normalization: a nullable field that was missing comes
  back as null. The schemas allow both there. The scripts that use it do not change.
- The seven views keep their names, columns and meaning.
- What a validator accepts is still decided by the validators, with the one exception under "Refusals".

## Non-goals

- No change to a contract's schema, or to the columns of the call graph's five tables.
- No conversion of layout 2 databases (none exists outside test directories); they are refused, as layout 1 was.
- No query command.

## Design

### Shapes

A **shape** is the schema reduced to what storage needs. `scripts/gen_runfiles.py` builds `scripts/runshapes.json` from
the schemas, resolving `$ref` and merging the fields beside it, and copies it, `runfiles.py` and the new
`scripts/runtables.py` into each plugin. `--check` covers all of them. A plugin therefore reads another's contract without reaching into that
plugin's directory. An unsupported schema construct, or two fields or lists that map to one name, stops the generator.

Six stored files have no schema: `depscan.json`, `ids.json`, `syft-image.json`, `profile.json`, `arazzo.lint.json` and
`run.json`. Their schemas are written by hand in `scripts/run-schemas/`: closed, minimal, with no `$ref`. They describe
storage, and are not contracts.
An envelope's shape holds only its own category.

### Mapping

| In the schema | In the database |
|---|---|
| a document | a root table named for the key (`access_matrix`), with at most one row |
| a list of objects | a child table, named by its path (`resilience_findings_handling`) |
| a map to objects or values | a child table with the column `_key` |
| an object | its fields, in the parent's row, prefixed with its name (`timeout_value`) |
| a string, integer, number, boolean | one column; a boolean is 0 or 1; `CHECK` on type and enum |
| a list of plain values, or of lists of them | one column holding a JSON array |
| an object with no declared fields | one column holding a JSON object |

- Every table has `_row INTEGER PRIMARY KEY`. A child has `_parent`, a foreign key to its parent's `_row` with
  `ON DELETE CASCADE`, and `_at`, its place in the list or map, with `UNIQUE(_parent, _at)`.
- A required field that cannot be null is `NOT NULL`, unless an object around it can be missing. The loader checks
  those, and names the path of the field.
- An optional or nullable object, and an optional list of objects or map, has a column of its own name: 1, or NULL when
  it is missing. So a missing list stays distinct from an empty one (`errors` missing means "not analyzed").

Lists of plain values stay in one column on purpose: a table for each would triple the number of tables. `json_each`
opens them, as the `evidence` view does.

### Foreign keys

Only where a script already refuses, or never writes, a dangling reference or a duplicate id, so no store is newly
refused. The build confirms both for each row and drops a row that fails:

| Column | Refers to |
|---|---|
| `synthesis.json` graph edges `from`, `to`; health `service_id` | graph node `id` |
| `synthesis.json` package graph edges `from`, `to`; `profile` | package graph node `id`; profile `id` |
| `resilience.json` `dependency_id` of findings and errors | `synthesis.json` graph node `id` |

Left out: the sweep's `dependency_id`, which the resilience checker does not tie to a dependency; a health condition's `subject_id`, which may be an identifier that is no graph node; and the access matrix's
persona and journey ids, which its checker verifies when it is sealed. A key there would refuse a later revision of
`personas.json` or `journeys.json` that is allowed today.

A referenced column is `UNIQUE`, and a referencing one is indexed. Keys are `DEFERRABLE INITIALLY DEFERRED`, so a
document is replaced by deleting its root row and inserting the new one in one transaction. SQLite ignores foreign keys
unless a connection turns them on, so the resolver does, before any transaction.

### Resolver

- All tables, the call graph's included, the indexes, the views and the manifest are created together, in the
  transaction of the first document. `LAYOUT` becomes 3. `read_tables` gives None when the run has no `call-graph.json`.
- `_check_database` compares the whole schema with what this plugin makes, as one set. Anything extra, missing or
  different is refused with one message: made by another version of the plugin; update the plugins or start a new run.
  This replaces the checks by name. The other trust rules of ADR-0005 stand.
- **Consequence:** a change to a contract's fields or enums makes existing run databases unreadable, and plugins
  installed at different versions refuse each other's runs. `shortcut: no migration; add one when a run must outlive a
  schema change`.
- `write_json` and `seal` load the document into tables. A stored document exists when its root table has a row.
- `read_json` rebuilds the document in schema order. The copy in the run directory and `read_sealed_bytes` are the
  rebuilt text, so a digest depends on the content only.
- `is_unchanged`, and the sealing of a document that is already stored, compare parsed documents, not text.

### Refusals

A document that does not fit its shape is refused through one error that names the path: an unknown field, a missing
required field, a wrong type or enum value, an integer over 64 bits, a duplicate referenced id,
text that is not Unicode (a file name in another encoding). Most schemas allow unknown fields today, and a
validator passes them. They would have no column, so the store now refuses them, before the draft is deleted; the
producer removes the field and seals again.

A dangling foreign key is found with `PRAGMA foreign_key_check` before the copy is written, and refused the same way.

### State

Unchanged from #211, except that a read is one transaction, as a document is now rows of several tables. A second run is
a new file; overlapping stores are serialized by SQLite; a document is stored whole
or not at all.

## What else changes

- `run-database.md` describes the mapping, the tables, layout 3 and the views, and how to replace a query on
  `documents.body`. ADR-0006 records the decision and what it replaces in ADR-0005. `docs/ARCHITECTURE.md`, `CLAUDE.md`
  (the generator's inputs) and `verify-marketplace.sh` follow.
- No contract or plugin version changes.

## Tests

- Each example contract, and each index as its script produces it, is rebuilt equal to what was stored, with missing and
  empty lists told apart.
- The views and the worked queries give the rows they give today.
- One refusal test for an unknown field, as it would lose data, and one for a dangling foreign key.
- Existing tests keep what they assert. Fixtures that store a partial document become complete ones.

## Defaults I chose

- Unknown fields are refused at the store instead of kept in a side column.
- Lists of plain values are JSON array columns.
- All tables are created up front, so a view or query over a contract the run lacks is empty, not an error. A
  database with almost nothing in it grows from 12 KB to 1.3 MB, mostly the indexes of `UNIQUE(_parent, _at)`.
- Layout 2 databases are refused, not converted, and so is a database of another schema version.
- A missing nullable field comes back as null.

## Done when

- No JSON document is stored, and `rg 'FROM documents'` finds nothing outside the history in `docs/`.
- A run's contracts can be read, reported and joined again after its run directory is deleted.
- The five CI checks pass.

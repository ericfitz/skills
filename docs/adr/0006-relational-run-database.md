# ADR-0006: a run's contracts are stored in generated tables

Status: accepted (human decision, Eric Fitzgerald, 2027-01-01, #212). The sections "Human decision" are Eric's; the other
sections are calls made by the design and build agents. Design and rationale:
`docs/superpowers/specs/2027-01-01-relational-run-database-design.md`.

## Context
ADR-0005 stored each contract as a JSON document, with views over two of them, and left relational tables as a later step.

## Human decision (Eric Fitzgerald, 2027-01-01)
The tables are generated from the JSON schemas by one generic loader: one table per list of objects, typed columns, enum
checks and parent keys, and a short hand-written list of foreign keys. Rejected: hand-written tables for each contract,
and tables for `synthesis.json` and `resilience.json` only.

## Human decision (Eric Fitzgerald, 2027-01-02)
The access matrix has no foreign keys to personas and journeys, so both stay free to be revised. Its checker verifies the
ids when it is sealed; an id that a later revision removes is listed in the report's input diagnostics. Rejected: keys
that would refuse such a revision.

## Calls made by the design and build agents
None of these is Eric's wording; each can be overruled.

- **Shapes.** `scripts/gen_runfiles.py` reduces the schemas to `runshapes.json` and copies it with `runtables.py` and
  `runfiles.py` into each plugin, so a plugin reads another's contract without reaching into its directory. Six stored
  files that have no contract have a storage schema in `scripts/run-schemas/`.
- **Scripts keep reading JSON.** `read_json` rebuilds the document. It equals the stored one, except that a nullable field
  that was missing is null.
- **Undeclared fields are refused** when a document is stored, also where the schema allows them: they have no column.
- **Lists of plain values** are JSON array columns, since a table for each would triple the number of tables.
- **Foreign keys** only where a script already refuses, or never writes, a dangling reference or a duplicate id.
- **The whole schema must match.** A database with any other table, index, view or trigger is refused.

## What this replaces in ADR-0005
- **Human decision 2**, documents with views over them. The seven views keep their names, columns and meaning.
- **Contents:** the `documents` table; the layout moves from 2 to 3. Runs of layout 2 are not converted.
- **Extra tables and views are allowed.** They no longer are.
- **Trust:** the resolver queries the contract and call graph tables, after the schema was compared, and still never a view.

The location, the one-source rule, `revise`, the freeze rule and the other trust rules stand.

## Consequences
- A change to a contract's fields or enums makes existing run databases unreadable to `runfiles.py`, and plugins
  installed at different versions may refuse each other's runs. There is no migration (`shortcut:` in the design).
- A run database takes at least about 1.3 MB.
- `resilience.json` can be stored only in a run that holds its `synthesis.json`.

# ADR-0005: a run's contracts are kept in a SQLite database in the analyzed repository

Status: accepted (human decisions, Eric Fitzgerald, 2026-12-28, #211). The section "Human decisions" is Eric's; the
other sections are calls made by the design and build agents. Design and rationale:
`docs/superpowers/specs/2026-12-28-run-database-design.md` (approved by Eric, 2026-12-28).

Partly replaced by [ADR-0006](0006-relational-run-database.md): contracts are stored in tables, not as JSON documents, and
what counts as this plugin's database.

## Context
A run's contracts were JSON files in the system temp directory (ADR-0004). A reboot could clear them, only the five
newest runs of a target were sure to be kept, and a question that spanned contracts needed a script.

## Human decisions (Eric Fitzgerald, 2026-12-28)

1. All run contracts move to SQLite, one database per run.
2. Contracts are stored as JSON documents, with SQL views over them. Relational tables are a later step (#212).
3. The database is in the analyzed repository: `.local/runs/`.
4. Order: this, then the call graph (#213), then #204, which is parked.

## Calls made by the design agent
None of these is Eric's wording; each is a design call he can overrule.

- **What is stored.** Every JSON file of a run that is not another tool's output: contracts and indexes,
  `summaries.json` and `arazzo.lint.json` included. Tool output, HTML, Markdown and text files, drafts, scratch,
  `--ref` snapshots, chaos plans and fuzzing results stay files.
- **The file.** `.local/runs/run.<run_id>.db`, mode 0600, rollback journal, a 10-second wait for the lock, created
  when the run's first document is stored, and set to 0600 again by each store, `join` and `path`.
  `.local/` is found by the rule of ADR-0004; a run keeps the database it has when a linked worktree gets its own `.local/` later, and two databases of
  one run that both hold something are refused. When git would show the file, `runfiles.py open` prints a note; nothing
  else does. Nothing edits `.gitignore`. Databases are never deleted.
- **Contents.** `documents(key, body)` and seven views; the manifest is the document `run.json`; the layout number
  moves from 1 to 2. The table and views are described in `discover/references/contracts/run-database.md`. Runs made
  before this change are not converted.
- **One source.** Scripts read stored documents from the database. The run directory holds read-only copies, which
  no script reads back. A copy is written before its store commits, so overlapping stores leave the newest, and a
  store that fails stores nothing. A process killed between the two leaves a copy of a document that was not stored;
  `path` refuses it, and `join` and `path` rewrite or remove it.
- **Changing a sealed contract** takes `runfiles.py revise`: edit the draft it writes, then seal it. It is refused
  for a contract a script writes and for one something was derived from.
- **After the run directory is gone,** `join --run <id>` or `join --run latest` restores the manifest and the copies.
  Drafts, reports, raw tool output and `--ref` snapshots are not restored.
- **The freeze rule** is checked in the storing transaction for stored documents. An existing chaos plan is a file,
  so its part of the check is not.
- **Trust.** `.local/runs/` can come with a cloned repository or an unpacked archive. Refused: a database that is not
  a regular file; one whose `-journal` is not a regular file, or ends with SQLite's journal magic (such a journal names
  a file that SQLite deletes on playback, and no run here writes one; any other journal is rolled back); one over
  512 MiB; at `join`,
  when the run directory has no manifest, one that git tracks, or whose `-journal`, `-wal` or `-shm` git tracks; one
  of another layout, with a schema refused below, or whose manifest names another run or target. `trusted_schema` is
  off, and the resolver queries only the `documents` table and SQLite's schema, never a view.
  Not refused: an untracked database, such as one from an unpacked archive, whose manifest names the run and this
  checkout's path is taken as a run, and so is one left by a checkout or pull that git reported as failed; outside a
  repository (no directory at or above the database's real one has a `.git`) nothing counts as tracked,
  and inside one a git that
  cannot run, answers with an error, does not finish or puts that repository's work tree elsewhere is refused, and so is a
  `.git` file at or below `.local/`, even one of your own (a submodule, linked worktree or separate git directory). Git is asked from that top, never from inside
  `.local/`, and tracked entries are matched to the files by device and inode; a run whose directory
  has its manifest is already running with its database, tracked or not. The directories above the database are not
  checked (see below). Limit (#217): a submodule directory that git left behind above `.local/`, with the tool
  started inside that directory, still counts as an ordinary repository, here and in `session`'s state-check guard.

## Calls made during the build
- A second `seal` replaces a stored contract only when `revise` left its marker file beside the draft; sealing
  identical text still succeeds. `summaries.json`, a rendering, is replaced by any draft. Limit: after `revise`, a
  draft deleted and rewritten by hand still counts as the revision when no command loaded the run in between
  (`join` does not drop a stale marker).
- A database is refused when it holds a trigger, an object SQLite did not record plainly, or a `documents` table or
  view that is not the one this plugin makes. Extra tables and views are allowed.
- `join` refuses inside `.git/` or a bare repository, as ADR-0004 decision 5 (#179) already does for `.local/`.
- The repository walk skips the top level's `.local/runs/`, so a scan does not count the run databases.
- Accepted: a `.local/runs` symlink that resolves is followed, so a cloned repository that carries one decides which
  directory the database is written to. One that does not resolve is refused when something is stored.
- `join --run latest` stops with an error on a locked database instead of using an older run. It says on stderr which
  newer databases it could not use and why (the first three, then a count); another checkout's run is not one of them.
- With `--lacks` (of a key that is not a rendering), `latest` considers only the five newest runs of the target, as
  many as retention kept before the databases.

## What this replaces in ADR-0004
- **Call 1, where contracts live.** A run's JSON contracts and indexes are in the database, not only in the run
  directory.
- **The first consequence, that old runs are pruned.** Run directories and their other files are pruned as before;
  databases are not.
- **The consequence that a reboot makes earlier runs unreachable.** It no longer holds for a run that has a
  database.
- **Call 3, how run files are read.** A stored document is read from the database, not from a path in the run
  directory. Its `run_id` is still checked on every read.

Run ids (call 2), pairing by run, and no caller-chosen paths (call 4) stand.

## Consequences
- Discovery writes a new thing into the analyzed repository: `.local/runs/`.
- The databases grow without limit until someone deletes them (`shortcut:` in `scripts/runfiles.py`).

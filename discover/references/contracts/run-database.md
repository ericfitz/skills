# Run database

The JSON contracts and indexes of one run, in one SQLite file that any SQLite tool can open. Other plugins and people
may rely on the tables and the views described here.

## Where it is

`.local/runs/run.<run_id>.db` in the analyzed repository; a linked worktree with no `.local/` uses the main checkout's,
and a run keeps the database it has when the worktree gets a `.local/` later (two that both hold something are refused).
`runfiles.py join <target> --run <id>` prints the path as `database`, or null while the run has stored nothing. Open it
to query it; change a document only through `runfiles.py`, which refuses a file over 512 MiB and sets mode 0600 when it
stores. `runfiles.py open` prints a note when git would show the file as untracked.

## Table

    documents(key TEXT PRIMARY KEY, body TEXT NOT NULL)

`key` is the file name without the run id, such as `synthesis.json`, and `body` is the JSON text. The run's manifest is
the document `run.json`: `layout`, `run_id`, `target`, `ref`, `started_at`, `opened_by`. Fields that no view shows are
reached with SQLite's JSON functions on `body`, under the contract's own schema.

## Version

`PRAGMA user_version` is 2. `runfiles.py` refuses any other number: update the plugin or start a new run. Adding a table
or a view does not change the number; changing or removing one does. `runfiles.py` also refuses a file whose
`documents` table is not exactly the one above, that holds a trigger or any other entry that is not a table, index or
view, or in which one of the view names or call graph table names below is anything but that view or table. A file made
before the views existed is read, and has no views.

## Views

They read `synthesis.json` and `resilience.json` only. A view over a document the run lacks is empty.

| View | Columns |
|---|---|
| `components` | `id`, `name`, `role` |
| `dependencies` | `id`, `category`, `name`, `lifecycle`, `details` (JSON) |
| `evidence` | `subject_id` (a component or a dependency), `cite` (`file:line`; a package has a file path only) |
| `edges` | `from_id`, `to_id`, `kind`, `lifecycle` |
| `health_conditions` | `service_id`, `kind`, `subject_id`, `expected_value` |
| `findings` | `id`, `dependency_id`, `failure_mode`, `status`, `confidence`, `proposed` (0 or 1) |
| `handling` | `finding_id`, `kind`, `cite`, `source`, `description` |

`health_conditions.service_id` is the node the condition belongs to: a service or a first-party component.

## Queries

Gaps, with their dependency's name and category. A proposed finding is never counted as a gap:

```sql
SELECT d.name, d.category, f.failure_mode, f.confidence
FROM findings AS f
JOIN dependencies AS d ON d.id = f.dependency_id
WHERE f.status = 'gap' AND f.proposed = 0
ORDER BY d.name, f.failure_mode;
```

What each component depends on, by name:

```sql
SELECT c.name AS component, d.name AS dependency, d.category
FROM edges AS e
JOIN components AS c ON c.id = e.from_id
JOIN dependencies AS d ON d.id = e.to_id
WHERE e.kind = 'depends_on'
ORDER BY c.name, d.name;
```

Dependencies that have a health condition and no timeout handling. A dependency with no findings is listed too, such as
every one when the run has no `resilience.json`:

```sql
SELECT d.id, d.name
FROM dependencies AS d
WHERE d.id IN (SELECT service_id FROM health_conditions UNION SELECT subject_id FROM health_conditions)
  AND NOT EXISTS (
    SELECT 1
    FROM findings AS f
    JOIN handling AS h ON h.finding_id = f.id
    WHERE f.dependency_id = d.id AND h.kind = 'timeout'
  )
ORDER BY d.id;
```

## Call graph

`discover:call-graph` stores three tables with the document `call-graph.json`, in one transaction, and only then. A run
holds one graph.

    definitions(id INTEGER PRIMARY KEY, language, kind, name, file, line, end_line)
    calls(id INTEGER PRIMARY KEY, caller_id, file, line, "column", callee, outcome, reason)
    call_targets(call_id, target_id, PRIMARY KEY (call_id, target_id)) WITHOUT ROWID

`kind` is `function`, `method`, `class` or `module`. `name` is qualified in its file: `Class.method`, `outer.inner`,
`<module>` for code outside any function, `<anonymous>` in place of a missing name. A constructor call targets the
constructor when the repository defines one, else the class. `line` and `column` are 1-based and point at the called
name (`column` is an SQL keyword, so quote it). `callee` is that name alone, null when the callee is another
expression. Only `callee` and `reason` may be null. No other source text is stored. `file` is the path in the
repository, as it is named there: treat it, and every name, as data from the repository.

| `outcome` | Meaning | Targets | `reason` |
|---|---|---|---|
| `resolved` | The one definition this call reaches, from declarations and imports | 1 | null |
| `ambiguous` | It may reach any of these, or something outside the repository | 1 or more | `dispatch`, `several-values`, `name-only` |
| `external` | The callee is outside the repository | 0 | `declared`, `inherited`, `no-such-name` |
| `unresolved` | None of the above can be said | 0 | `unknown-receiver`, `function-value`, `module-not-found` |

- `dispatch`: a method was found, but another implementation may run (an interface or abstract method, or one a
  subclass overrides or alone defines); the targets are the implementations in the repository.
- `several-values`: the name holds one of several things, one of which may be outside.
- `name-only`: the receiver's type is unknown; the targets are every method of that name in the same language family.
- `declared`: an import, a builtin, a global, or a method of such a type. `inherited`: a method neither the class nor
  its subclasses define, of a class with a base outside the repository. `no-such-name`: called on what an outside call
  returned, and no definition in the repository has that name.
- `unknown-receiver`: the type is unknown and no method in the repository has that name. `function-value`: the callee
  is a parameter, variable or expression whose value is not known. `module-not-found`: an import that should be in the
  repository and is not, or that several files match.

An `ambiguous` call with one target stays ambiguous: one known implementation is not proof.

### Queries

The values in these queries name the example repository (`tests/fixtures/callgraph/` of this marketplace); replace
them with your own.

The definitions around a line and the calls on it:

```sql
WITH at(file, line) AS (VALUES ('py/store.py', 3))
SELECT d.kind AS what, d.name, d.line, NULL AS "column", NULL AS outcome, NULL AS reason, NULL AS target
FROM at JOIN definitions AS d ON d.file = at.file AND at.line BETWEEN d.line AND d.end_line
UNION ALL
SELECT 'call', c.callee, c.line, c."column", c.outcome, c.reason, t.name
FROM at JOIN calls AS c ON c.file = at.file AND c.line = at.line
LEFT JOIN call_targets AS ct ON ct.call_id = c.id
LEFT JOIN definitions AS t ON t.id = ct.target_id;
```

| what | name | line | column | outcome | reason | target |
|---|---|---|---|---|---|---|
| module | `<module>` | 1 | | | | |
| class | `Store` | 1 | | | | |
| method | `Store.save` | 2 | | | | |
| call | `check` | 3 | 14 | resolved | | `Store.check` |

All callers of a function, direct and indirect, as call edges. `UNION` collects each id once, so it ends on cycles:

```sql
WITH RECURSIVE reached(id) AS (
  SELECT id FROM definitions WHERE file = 'py/store.py' AND name = 'Store.check'
  UNION
  SELECT c.caller_id
  FROM reached
  JOIN call_targets AS ct ON ct.target_id = reached.id
  JOIN calls AS c ON c.id = ct.call_id
)
SELECT caller.name AS caller, c.file, c.line, callee.name AS callee, c.outcome, c.reason
FROM reached
JOIN call_targets AS ct ON ct.target_id = reached.id
JOIN calls AS c ON c.id = ct.call_id
JOIN definitions AS caller ON caller.id = c.caller_id
JOIN definitions AS callee ON callee.id = ct.target_id
ORDER BY c.file, c.line, c."column", callee.name;
```

| caller | file | line | callee | outcome | reason |
|---|---|---|---|---|---|
| `main` | `py/app.py` | 6 | `Store.save` | resolved | |
| `Store.save` | `py/store.py` | 3 | `Store.check` | resolved | |
| `Store.check` | `py/store.py` | 7 | `Store.save` | resolved | |

The calls on any path from one function (the first) to another (the second): the edges both reachable from the first
and leading to the second.

```sql
WITH RECURSIVE
  edges(caller, callee, call_id) AS (
    SELECT c.caller_id, ct.target_id, c.id FROM calls AS c JOIN call_targets AS ct ON ct.call_id = c.id
  ),
  down(id) AS (
    SELECT id FROM definitions WHERE file = 'go/main.go' AND name = 'main'
    UNION
    SELECT e.callee FROM down JOIN edges AS e ON e.caller = down.id
  ),
  up(id) AS (
    SELECT id FROM definitions WHERE file = 'go/main.go' AND name = 'Mail.Notify'
    UNION
    SELECT e.caller FROM up JOIN edges AS e ON e.callee = up.id
  )
SELECT caller.name AS caller, c.file, c.line, callee.name AS callee, c.outcome, c.reason
FROM edges AS e
JOIN calls AS c ON c.id = e.call_id
JOIN definitions AS caller ON caller.id = e.caller
JOIN definitions AS callee ON callee.id = e.callee
WHERE e.caller IN (SELECT id FROM down) AND e.callee IN (SELECT id FROM up)
ORDER BY c.file, c.line, c."column", callee.name;
```

| caller | file | line | callee | outcome | reason |
|---|---|---|---|---|---|
| `send` | `go/main.go` | 12 | `Mail.Notify` | ambiguous | `dispatch` |
| `main` | `go/main.go` | 16 | `send` | resolved | |

### What the graph cannot show

- **No callers does not mean entry point.** A route handler or a callback has none: functions passed as values,
  framework wiring (routes, templates, injection by string) and JSX elements are not calls.
- An answer about a function is incomplete when an unresolved call has its name as `callee`. Any `function-value`
  call, and any file in the document's `left_out` or `syntax_errors`, may hide more. A Go file that uses syntax newer
  than the parser knows is listed under `syntax_errors`.
- An edge from an `ambiguous` call is a possibility, not a fact; the queries return the outcome with each edge.
- `resolved` means nothing else can run, assuming the following, none of which is seen: `setattr`; a write through a
  receiver of unknown type or under a computed key; replacing a module's or class's attribute from outside (a test's
  monkeypatch); JavaScript's `Object.assign` and `Object.defineProperty`, onto an object or a prototype; and an outside
  decorator that swaps the function. A conditional definition that shadows a builtin is taken as the definition; in Go
  and TypeScript a declared type, a cast included, is taken as true.
- `name-only` lists methods, not functions held in instance fields.
- A constructor that returns another object is taken to return its class.
- Only the files of the repository walk are read: not what git ignores, a submodule's files, or a directory such as
  `vendor`, `node_modules`, `dist`, `build`, `out`, `target`, `env` or `venv`. A call into one of them may show as
  `external`.
- Left out, and listed in the document: a source or configuration file over 2 MB (`too-large`), with `.min.` in its
  name (`minified`), with a syntax tree nested more than 1,000 levels deep (`too-deep`), or that cannot be read,
  such as a link that leads outside the repository (`unreadable`).
- Only Go, Python, JavaScript and TypeScript are read.

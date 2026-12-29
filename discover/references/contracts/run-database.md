# Run database

The JSON contracts and indexes of one run, in one SQLite file that any SQLite tool can open. Other plugins and people
may rely on the table and the views described here.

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
view, or in which one of the view names below is anything but that view. A file made before the views existed is read,
and has no views.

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

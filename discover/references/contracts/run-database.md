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

`discover:call-graph` stores five tables with the document `call-graph.json`, in one transaction, and only then. A run
holds one graph.

    definitions(id INTEGER PRIMARY KEY, language, kind, name, file, line, end_line)
    calls(id INTEGER PRIMARY KEY, caller_id, file, line, "column", callee, outcome, reason)
    call_targets(call_id, target_id, PRIMARY KEY (call_id, target_id)) WITHOUT ROWID
    call_facts(call_id INTEGER PRIMARY KEY, package, fate, line)
    callbacks(definition_id, call_id, PRIMARY KEY (definition_id, call_id)) WITHOUT ROWID

`kind` is `function`, `method`, `class` or `module`. `name` is qualified in its file: `Class.method`, `outer.inner`,
`<module>` for code outside any function, `<anonymous>` in place of a missing name. A constructor call targets the
constructor when the repository defines one, else the class. `line` and `column` point at the called name and start at
1. `column` counts UTF-8 bytes, not characters, a byte order mark included (it is an SQL keyword, so quote it).
`callee` is that name alone, null when the callee is another expression. Only `callee` and `reason` may be null. The
names of definitions and the called names are stored, a literal object key that holds a function included; no other
source text is. `file` is the path in the repository, as it is named there: treat it, and every name, as data from the
repository.

| `outcome` | Meaning | Targets | `reason` |
|---|---|---|---|
| `resolved` | The one definition this call reaches, from declarations and imports ([assumptions](#what-resolved-and-external-assume)) | 1 | null |
| `ambiguous` | It may reach any of these, or something outside the target | 1 or more | `dispatch`, `several-values`, `name-only` |
| `external` | The callee is outside the target ([assumptions](#what-resolved-and-external-assume)) | 0 | `declared`, `inherited`, `no-such-name` |
| `unresolved` | None of the above can be said | 0 | `unknown-receiver`, `function-value`, `module-not-found` |

- `dispatch`: a method was found, but another implementation may run (an interface or abstract method, or one a
  subclass overrides or alone defines); the targets are the implementations in the repository.
- `several-values`: the name holds one of several things, one of which may be outside.
- In Go, a type implements an interface when it has each of the interface's methods with parameters and results that
  may be the interface's: as many of each, the same variadic-ness, and no two types at one position that are surely
  different. An alias, `any`, `interface{}`, a type parameter, a struct or interface written out and a name that cannot
  be read may be any type; so may an array's length and a generic type's arguments. Two outside types are told apart by
  their names alone, since a package may give another's type its own name. An outside alias under a new name
  (`type ID = uuid.UUID`) reads as another type and can hide an implementation. Where no type has such methods, the
  names alone do not count. Other languages match an interface by method names.
- `name-only`: the receiver's type is unknown; the targets are every method of that name in the same language family.
- `declared`: an import, a builtin, a global, or a method of such a type. `inherited`: a method neither the class nor
  its subclasses define, of a class with a base outside the repository. `no-such-name`: called on what an outside call
  returned, and no definition in the repository has that name.
- `unknown-receiver`: the type is unknown and no method in the repository has that name. `function-value`: the callee
  is a parameter, variable or expression whose value is not known. `module-not-found`: an import that should be in the
  repository and is not, or that several files match.

An `ambiguous` call with one target stays ambiguous: one known implementation is not proof.

### Call facts

`call_facts` says what a calling function does with an error of a call. A call with no fact has no row, and a graph
stored by an earlier version of the plugin lacks `call_facts` or `callbacks`.

- `package`: the outside package an `external` call goes to, as imported: in Python the first part of the module's
  name (`sqlalchemy`), the whole name for the standard library (`urllib.request`, also as `from urllib import
  request` or `import urllib.request`; so too `http.client` and `xmlrpc.client`); in JavaScript and TypeScript without
  a path into it (`lodash`, `@angular/common`; but Angular's HTTP client keeps its path, `@angular/common/http`, as the
  rest of `@angular/common` is no client), `node:` before Node's own (`node:fs`), and `<global>.fetch` for a call
  on a global; in Go the import path; null when longer than 300 characters. It is found from the syntax: through imports, names, fields, declared types and
  what the repository's functions return. Null for another outcome, when nothing leads to an import (a builtin, a
  literal), when it leads to several, or when the way is longer than 64 steps (about 16 reassignments).
- `fate`, with `line` the line of the handler or, with no handler, of the call that defers the error. It is read from
  the syntax and, for coroutines and promises, what the call may run. A null fate, or no row, means the error passes to
  the caller. `line` is null without a fate. A link of another call's chain has no row at all, no `package` either: in
  Go the receiver of another call (`db.Where(x)` in `db.Where(x).First(&y)`), whose error surfaces at the outer call;
  in JavaScript and TypeScript a `then`, `catch`, `finally`, `pipe` or `subscribe`, whose chain's first call carries the
  fate. Nor has a Go call whose result is a plain value (below).

| `fate` | Python | JavaScript and TypeScript | Go |
|---|---|---|---|
| `caught` | Inside a `try` with a handler for every error (bare `except`, `Exception`, `BaseException`) in which neither it nor a named handler before it has a `raise` or ends the process, or inside `contextlib.suppress` of `Exception` or `BaseException` | Inside a `try` whose `catch` has no `throw` and no exit, or with such a function, or a name, given to `.catch`, second to `.then` or as the error handler of `subscribe` in the call's own chain, or a `catchError` there that takes it (below) | `if err != nil` whose body neither passes the failure on nor ends the process, and only looks at the error or hands it to functions (below); nothing after the check sees it (`line`: the `if`) |
| `named` | Inside a `try` with no handler for every error, in which no handler has a `raise` or ends the process (`line`: the first handler), or inside `contextlib.suppress` of other types. Which errors the types cover is not read, and errors of other types, which go on upward, are not followed there | | |
| `ignored` | | | The last name on the left of the call's assignment is `_`, and that result may be an error (below) (`line`: the assignment) |
| `stops` | | `subscribe` with no error handler: no argument, one function, or an object literal without `error`, spread or computed keys (`line`: the `subscribe`) | The body of the `if err != nil` has, at its top level, a call named `Fatal*`, `Panic*`, `panic` or `Exit` (`line`: that call) |
| `unclear` | A handler that raises on some paths, a handler for named types next to one that raises, one that calls `sys.exit`, `exit`, `quit` or `os._exit` or raises `SystemExit`, `KeyboardInterrupt` or `GeneratorExit`, one with an `assert` or `os.abort`, a catch-all that takes next to a named handler that raises, a generator expression under a guard, or a promise neither awaited nor returned (below) | A `catch` or handler that throws on some paths, calls `process.exit`, `process.abort`, `exit`, `reject`, `throwError`, `observer.error` or `subscriber.error`, or makes a `new Promise`; a handler that is neither written there nor a name; another member (`.toPromise`) called on the call's result; a form of `pipe` or `subscribe` not read (below); or a promise or observable nothing waits for (below) | Every form not in this table |

In Python the innermost `try` or `suppress` decides, passing over a `try` whose handlers all end in `raise` and have no `return`,
`break` or `continue`. Code in an `except`, `else` or `finally` is not guarded by its own `try`, and a function or
lambda body not by what surrounds its definition.

A promise is `unclear`, guarded or not, when it is:

- an argument of `create_task`, `ensure_future`, `run_coroutine_threadsafe` or `gather`, unless that call is awaited
  where it is written (`await gather(a(), b())` gives `a` and `b` the fate of the place; with `return_exceptions` it
  does not);
- a call with an `async def` of the repository among its targets (not an async generator) that is not awaited where it
  is written. `return f()` outside any guard passes to the caller instead.

A call with a generator function of the repository among its targets is `unclear` where it would be `caught` or `named`: it raises
where it is iterated.

Python limits, all of which can read as `caught` or as passing to the caller when the error is raised elsewhere:

- a generator of a target outside the repository, iterated after the guard has ended;
- a coroutine or future of a target outside the repository that is not awaited where it is made, other than as above;
- a function that is not `async` and returns a coroutine: its callers are not told;
- an exception stored by a handler and raised after the `try` (`err = e`, then `raise err`).

A Go call whose result is used as a plain value shows no sign of an error: an argument, an operand or condition, a
`switch` or `case` value, an index, a `range`, an element of a composite literal, or what one name is given that
is not named like an error and that the function does not read `.Error` or `.Err` from, return, or store in a field, an
element or a composite literal. A name is named like an error when it begins with `err` or ends in `err`, `Err` or
`Error`. These keep their row (`unclear`): an operand compared with `nil`; an argument of `errors.Join` or of an exit
(`Fatal*`, `Panic*`, `panic`, `Exit`), and the only argument of a call that is not `external`; a field of a composite
literal that is named like an error; a value sent on a channel; a call that may run a function of the repository whose last result is
`error`; a bare statement, `defer` and `go`.

In Go, the body of `if err != nil` takes the error when every mention of it in the body, nested `if`, `else` and
`switch` included, is an operand of a comparison, an argument of a call, or the receiver of a method or a field read.
What is made from it (what a call given it returns, the target of `errors.As`) is followed the same way through the
names the body declares, and returned from a function without an error result it passes the failure on when named like
an error. It is `unclear` when the error or such a value goes to a name from outside the body, a field, an element, a
stored composite literal, `append`, `copy` or a channel, or is used in a function literal, `go` or `defer`; and when a call
given it (a generic `f[int](err)`, or a method called on a value made from it, among them) is `unresolved` or may run a function of the repository that can end the process. A function can end the process
when it holds a call named as an exit, or holds a function that can, or runs one by a `resolved` call.

An assignment whose branch of an `if`, `else` or `switch` case ends without a use is followed to the first use after
that statement, when the name is declared outside the branch.

A `_` in the last place is `ignored` unless every function of the repository the call may run declares a last result
other than `error`, or the call is `external` and another name on the left is `err` or ends in `err`, `Err` or `Error`
(`errBody` is not such a name). Then that name
decides, and without one the fate is `unclear`.

In Go, a fate is read when the last name on the left is named like an error and the right side is the call or
`<call>.Error`, or for `r := <call>` followed by `if r.Error != nil`. The first use of the name after the assignment
decides: `if err != nil` alone, or `return ..., err`. A `return`, `break` or `continue` that can leave the block before
it makes the fate unknown. A call directly in a `return` passes to the caller (null), and so does an error when a
`return` in the body mentions it, or when the function's last result is `error` and that `return` gives something other
than `nil` in its place (a function literal by its own results). Code after the check that reads the name again makes it
`unclear`; `:=` gives it another value only where the name is already of the same block, and never in the initializer
of an `if`. The `line` of a Go `unclear` is that of the first use of the name or of the check, when it was found, else of
the call.

Go limits, which can read as `caught` or as passing to the caller when the error goes elsewhere:

- a function named like an exit (`Fatal*`, `Panic*`, `Exit`) that does not end the process reads as `stops`, and makes
  every function that certainly runs it `unclear` to hand an error to;
- a function that ends the process, reached only through an interface or an uncertain call further down, is missed, and
  the function given the error reads as handling it;
- a function of the repository that is given the error may store it, and reads as handling it, as does a method that
  collects errors (`list.Add(err)`);
- an outside call that is given the error may hand it back to the repository (a logging hook, a registered handler);
- a `recover` elsewhere may stop what reads as `stops`;
- a `return` in the body that gives a value standing for success, other than `nil`, reads as passing the failure on;
- these have no row, though an error may be in them: an outside call's only result compared with something other than
  `nil`; a name not named like an error that is only compared or passed on (`e := f()`, `if e != nil`); an argument of
  one of several, or of an `external` call other than `errors.Join`.

In JavaScript and TypeScript the innermost `try` with a `catch` decides, passing over one whose `catch` always throws
again. A `try` with only `finally` guards nothing, `catch` and `finally` are not guarded by their own `try`, and a
function, arrow function, class field or static block not by what surrounds it. The generator rule above holds too.

A call may give a promise unless its name ends in `Sync`, it is one of the language's own `Array`, `Boolean`, `console`,
`Date`, `Error`, `JSON`, `Map`, `Math`, `Number`, `Object`, `Set` and `String` or a member of one (not
`Array.fromAsync`), or what the repository's code says it gives is no promise. Such a call, and a chain with no handler,
is `unclear`, guarded or not, unless it is awaited where it is written, or returned (`return x`, an arrow function's
expression) outside any guard. A call of an outside function is therefore `unclear` when it is a statement of its own.

RxJS is read by the names `pipe`, `subscribe`, `catchError`, `throwError`, `of`, `firstValueFrom` and `lastValueFrom`,
along the call's own chain; the first link that decides, decides.

- In `pipe`, an argument that is not a call of a plain name is `unclear`; operators other than `catchError` change
  nothing.
- The function given to `catchError` raises again when every return is `throwError(...)`, or it ends in `throw`; it takes
  when every return is `of(...)`, `EMPTY`, `NEVER`, a written value, a member (`this.fallback$`) or a parameter after
  the first. By name, or as the only call it returns, it is
  judged by that one function of the repository. A handler that returns nothing, `null`, or on only some paths
  `throwError` is `unclear`.
- A returned observable passes to the caller, inside a `try` too. `firstValueFrom` and `lastValueFrom` make it a promise.
- A call returned by a function that a flattening operator is given (`switchMap(() => this.api.get(u))`; `mergeMap`,
  `concatMap`, `exhaustMap`, `flatMap`, `expand`, `catchError`, `retryWhen`) errors into that chain: it has what the rest
  of the chain decides, and is `unclear` where that says nothing. Another operator (`map`, `tap`, `filter`, `finalize`)
  subscribes to nothing, so only a call that gives no promise or observable has the chain's fate there; any other is
  `unclear`.

JavaScript limits, all of which can read as `caught` or as passing to the caller when the error is raised elsewhere:

- a handler given by name to `subscribe`, or to `catch` or `then` when it is not a function of the repository, is taken
  to handle the error, whatever it does;
- an error a handler hands on by other means (`subject$.error(e)`, an observer of another name), stores, or throws
  later;
- an observable or another lazy value that fails after the `try` has ended;
- a function that returns a promise on one path and a literal on another, with no type that says so.

`stops` can be wrong where `subscribe` is not RxJS's (a store's listener), or where the chain's observable is never the
one that runs (a call returned from `tap`); and where an operator of the repository's or another library's swallows the
error, as only `catchError` is read.

### Callbacks

A row of `callbacks` says that the function `definition_id` is written as an argument of the call `call_id`, and that
its error may come out of that call. Such a function has no edge in `call_targets` from it. Which functions have a row:

- Go: a function literal whose last declared result is `error`, given to a call whose result is used as one: not a
  statement of its own, `defer`, `go`, a plain value or the receiver of another call. `g.Go(func() error {...})` has
  none.
- JavaScript and TypeScript: an arrow function or function expression given to a call that is, or starts a chain that
  is, awaited or returned, or to one that is not a statement of its own and surely gives no promise (the rule under Call facts). Not the
  functions of `then`, `catch`, `finally`, `pipe` and `subscribe`, nor of a `pipe` operator that is none of these.
- Python: a `lambda` given to a call that is not a statement of its own, unless it runs an `async def` of the
  repository that is neither awaited nor returned.

### What `resolved` and `external` assume

`resolved` means nothing else can run, and `external` that nothing in the target can, assuming the following, none of
which is seen:

- `setattr`; a write through a receiver of unknown type or under a computed key; replacing a module's or class's
  attribute from outside (a test's monkeypatch);
- JavaScript's `Object.assign` and `Object.defineProperty`, onto an object or a prototype, and a write to the global
  object through a parameter or `Object.assign`;
- a constructor that returns another object;
- an alias that only a build tool's own configuration defines and that is a valid package name;
- an outside decorator that swaps the function.

These are taken as true:

- a conditional definition that shadows a builtin is the definition;
- a value declared as a class or interface, a cast included, is of that type or a subtype, in Python too: a test double
  passed for it is not seen;
- a method's first parameter is an instance of its class;
- a top-level name of a JavaScript or TypeScript script (a file with no `import`, `export`, `require` or
  `module.exports`, and not `.mjs`, `.cjs`, `.mts` or `.cts`) is loaded by the other scripts that use it;
- an absolute Python import with no other match reaches the only file of that name in the repository (never for a
  standard library name).

How to read the answers:

- `external` means outside the target, not outside the repository: with a target below the repository's top, a call
  into the rest of the repository is `external` (a relative import that leaves the target is `module-not-found`).
- A call of a function that one of the repository's own decorators wraps is `ambiguous` and lists the wrapped function.
- Two calls can have the same file, line and column (`f()()`); only `id` tells them apart.

### What to expect

Measured on 2026-12-29 on two product repositories and this marketplace's own:

| Language | Calls | External | Resolved | Ambiguous | Unresolved |
|---|---|---|---|---|---|
| Go | 113,766 | 58% | 32% | 6% | 3% |
| TypeScript | 86,780 | 67% | 23% | 3% | 7% |
| Python | 48,034 | 49% | 38% | 3% | 10% |

- Go and TypeScript were compared with what their compilers say about the same calls. Go: none of 31,573 named targets
  was wrong, and 8 of about 60,000 `external` were. TypeScript: none of 17,389 named targets was wrong, and 4 of about
  54,000 `external` were.
- On 2026-12-30, after Go interfaces came to be matched by signature, the targets of 1,732 interface calls of the Go
  repository were compared with what the compiler says can run: 15 of 5,064 were not implementations (in 8 calls), and
  no implementation in the repository was left out. By method names alone, 6,677 of 11,726 were not.
- Python was compared with the calls observed at run time while this marketplace's test suite ran: none of 13,767
  `resolved` calls was wrong.
- What becomes of the errors of client calls was checked on 2026-12-30 by reading the source of 30 sampled results over
  the three repositories, half of them settled by the tables alone and half judged by a model: 28 were right, 2 could be
  argued either way, and none was wrong. An earlier sample had 5 wrong ones, whose causes were removed.
- Of the `external` calls, `call_facts.package` is known for 92% in Go, 96% in TypeScript and 57% in Python.
- For most client calls something stays undetermined, for the most part as the code handles an error in a way that is
  not read, or as a caller is not certain: of all client calls, no answer and no path to judge for 65% in Go, 72% in
  TypeScript and 28% in Python.
- The largest graph took 9 seconds.

### Queries

The values in these queries name the example repository (`tests/fixtures/callgraph/` of this marketplace); replace
them with your own.

File and function names come from the repository and can hold quotes, backticks, `$()` and newlines. Never put one
into a statement or a command line as text: bind it as a parameter, or look the definition up first and select by its
`id`. Pass the SQL on standard input from a quoted heredoc, never inside a double-quoted shell argument:

    sqlite3 <database> <<'SQL'
    SELECT id, file, line, name FROM definitions WHERE line = 2;
    SQL

The definitions around a line and the calls on it:

```sql
WITH at(file, line) AS (VALUES ('py/store.py', 3))
SELECT d.kind AS what, d.name, d.line, NULL AS "column", NULL AS outcome, NULL AS reason,
  NULL AS target, NULL AS target_file, NULL AS target_line
FROM at JOIN definitions AS d ON d.file = at.file AND at.line BETWEEN d.line AND d.end_line
UNION ALL
SELECT 'call', c.callee, c.line, c."column", c.outcome, c.reason, t.name, t.file, t.line
FROM at JOIN calls AS c ON c.file = at.file AND c.line = at.line
LEFT JOIN call_targets AS ct ON ct.call_id = c.id
LEFT JOIN definitions AS t ON t.id = ct.target_id;
```

| what | name | line | column | outcome | reason | target | target_file | target_line |
|---|---|---|---|---|---|---|---|---|
| module | `<module>` | 1 | | | | | | |
| class | `Store` | 1 | | | | | | |
| method | `Store.save` | 2 | | | | | | |
| call | `check` | 3 | 14 | resolved | | `Store.check` | `py/store.py` | 5 |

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
SELECT caller.name AS caller, c.file, c.line, c."column", callee.name AS callee,
  callee.file AS callee_file, callee.line AS callee_line, c.outcome, c.reason
FROM reached
JOIN call_targets AS ct ON ct.target_id = reached.id
JOIN calls AS c ON c.id = ct.call_id
JOIN definitions AS caller ON caller.id = c.caller_id
JOIN definitions AS callee ON callee.id = ct.target_id
ORDER BY c.file, c.line, c."column", callee.file, callee.line, callee.name;
```

| caller | file | line | column | callee | callee_file | callee_line | outcome | reason |
|---|---|---|---|---|---|---|---|---|
| `main` | `py/app.py` | 6 | 11 | `Store.save` | `py/store.py` | 2 | resolved | |
| `Store.save` | `py/store.py` | 3 | 14 | `Store.check` | `py/store.py` | 5 | resolved | |
| `Store.check` | `py/store.py` | 7 | 18 | `Store.save` | `py/store.py` | 2 | resolved | |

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
SELECT caller.name AS caller, c.file, c.line, c."column", callee.name AS callee,
  callee.file AS callee_file, callee.line AS callee_line, c.outcome, c.reason
FROM edges AS e
JOIN calls AS c ON c.id = e.call_id
JOIN definitions AS caller ON caller.id = e.caller
JOIN definitions AS callee ON callee.id = e.callee
WHERE e.caller IN (SELECT id FROM down) AND e.callee IN (SELECT id FROM up)
ORDER BY c.file, c.line, c."column", callee.file, callee.line, callee.name;
```

| caller | file | line | column | callee | callee_file | callee_line | outcome | reason |
|---|---|---|---|---|---|---|---|---|
| `send` | `go/main.go` | 12 | 4 | `Mail.Notify` | `go/main.go` | 9 | ambiguous | `dispatch` |
| `main` | `go/main.go` | 16 | 2 | `send` | `go/main.go` | 11 | resolved | |

### What the graph cannot show

- **No callers does not mean entry point.** A route handler or a callback has none: functions passed as values,
  framework wiring (routes, templates, injection by string) and JSX elements are not calls.
- Code that runs without a call written there has no edge: reading an attribute or a property runs its getter, a
  decorator written without `()` is applied, and an operator or a built-in runs a special method (`len(x)` has no edge
  to `__len__`).
- An answer about a function is incomplete when an unresolved call has its name as `callee`. That name is the last
  part of the function's `name` (`save` for `Store.save`), and for a constructor the class's name. A call is stored
  under the name written there: one made through an import alias carries the alias, and a call of an instance the
  variable's name. Also, a subclass calls its base's constructor as `__init__` in Python and `super` in JavaScript and
  TypeScript. Any `function-value` call, and any file in the document's `left_out` or `syntax_errors`, may hide more.
  A Go file that uses syntax newer than the parser knows is listed under `syntax_errors`.
- An edge from an `ambiguous` call is a possibility, not a fact; the queries return the outcome with each edge.
- `name-only` lists methods, a function written in an object literal included, and, for `this` in an object literal,
  also a function that the literal's property of that name was given. A function held in an instance field, or one
  declared elsewhere and stored in a literal that another receiver calls, is not listed.
- A class is taken as a possible subclass of a repository class when it names that class, or when the class is given,
  by position or keyword, to a call that is written as its base or that made what its base names. A base made in any
  other way is not seen, among them: a made base written to an attribute of an object (`DB.Base = mix(X)`), an
  attribute of an object that was given a base (`db = SQLAlchemy(model_class=Base)`, `class User(db.Model)`), a made
  base assigned as part of a tuple (`A, B = 1, mix(X)`), an attribute that the object's or class's own base gives it,
  a module's value exported again by another CommonJS module (`module.exports = require('./both')`), a class inside an object or list argument
  (`mix({'base': X})`, `mix([X])`), a list of bases built at run time, and a factory in the repository that returns a
  class from its argument through a variable that is not followed, or that names the class itself and is called
  without it (`def make(): return mix(X)`, then `M = make()`). A call in the base may then be `resolved` although
  the subclass overrides it; on the subclass, an inherited call is `external inherited` and its construction
  `resolved` to it, unless the graph has another reason to be uncertain of them.
- A name that a starred module's `__all__` leaves out is still followed to what that module gives it, so a call may
  be `ambiguous` that could have been `resolved`.
- An import of one of the repository's own packages by its name, or of a directory whose `package.json` names an entry
  file, is `module-not-found`.
- Only the files of the repository walk are read: not what git ignores, a submodule's files, or a directory such as
  `vendor`, `node_modules`, `dist`, `build`, `out`, `target`, `env` or `venv`. A call into one of them may show as
  `external`.
- Left out, and listed in the document: a source or configuration file over 2 MB (`too-large`), with `.min.` in its
  name (`minified`), with a syntax tree nested more than 1,000 levels deep or more than 10,000 brackets open at once
  (`too-deep`; such a source file is not parsed, and brackets in strings and comments count), or that cannot be read,
  such as a link that leads outside the repository (`unreadable`).
- A build over 5,000,000 target rows, 300 seconds or 2 GiB of memory is refused, and a graph that would take the
  database over 512 MiB is not stored; in each case nothing is stored. Time and memory are checked once a second, so
  the peak can pass 2 GiB, by 1.3 GiB in the measured cases, before the refusal. The parser may also finish its work
  at the end of a file before the refusal is reported (3 seconds measured, 7 at worst).
- Only Go, Python, JavaScript and TypeScript are read.

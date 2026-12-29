# Call graph in the run database

Status: approved for autonomous work (Eric, 2026-12-29); design calls below are the agent's unless marked (Eric).
Issue: #213. First user: #204 (errors nothing catches).

## Why

Several questions need "who calls this" across a whole repository: which entry point an uncaught error reaches, which
request uses a dependency. A model that traces calls by reading is slow and not repeatable. A script can do it.

**Goals**

1. Every call in Go, Python, JavaScript and TypeScript source gets one honest outcome. Nothing is guessed.
2. Callers of a function, and paths from an entry point, come from SQL on the run's database.
3. The result says how much was resolved, per language.

**Non-goals:** calls made through framework wiring (routes, templates, dependency injection by string), JSX elements,
functions passed as values, other languages, any judgment about errors (#204), and a query command: SQL is enough.

## Decisions

- (Eric) A script on tree-sitter, not tracing by the model; durable; a versioned contract with a worked example.
- (Eric) Its own skill, `discover:call-graph`. `synthesize` does not run it.
- Off the shelf: `stack-graphs` is archived; SCIP indexers and compiler APIs are exact, but each needs its language's
  toolchain and an installed, building project. Rejected: discovery executes nothing in the target.

## Evidence

A throwaway prototype ran on three repositories on 2026-12-29 and was compared with what the Go and TypeScript
compilers say about the same calls.

| Language | Calls | External | Resolved | Ambiguous | Unresolved |
|---|---|---|---|---|---|
| Go | 117,523 | 61% | 32% | 6% | 1% |
| TypeScript | 86,578 | 67% | 24% | 4% | 5% |
| Python | 56,797 | 50% | 36% | 3% | 11% |

Python was not compared with anything, and the prototype guessed in two places this design does not (a module name that
matches several files, a name that may come from outside), so its resolved share will be lower.

- A target it named was wrong 3 times in 31,204 (Go) and once in 17,432 (TypeScript).
- "External" was wrong for 246 of about 62,000 Go calls and 115 of about 53,000 TypeScript calls. The causes: types
  declared inside a function, and local variables that hold a function. Both can be fixed.
- Parsing and resolving the largest repository (1,343 files) took under 5 seconds.

## Outcomes

| Outcome | Meaning | Targets |
|---|---|---|
| `resolved` | The one definition this call reaches, from declarations and imports | exactly 1 |
| `ambiguous` | It may reach any of these, or something outside the repository | 1 or more |
| `external` | The callee is outside the repository | 0 |
| `unresolved` | None of the above can be said | 0 |

`reason` says why, from a closed list; it is null for `resolved`:

- `ambiguous`: `dispatch` (a method was found, but another implementation may run: an interface or abstract method, or
  one a subclass overrides or alone defines; the targets are the implementations in the repository), `several-values`
  (the name
  holds one of several things, one of which may be outside, as after `try: import x` / `except ImportError`),
  `name-only`
  (the receiver's type is unknown; the targets are every method of that name in the same language family).
- `external`: `declared` (an import, a builtin, a global, a method of such a type), `inherited` (a method that neither
  the
  repository's class nor its subclasses define, of a class with a base outside it), `no-such-name` (called on what an
  outside call returned, and
  no definition in the repository has that name).
- `unresolved`: `unknown-receiver` (type unknown, and no method in the repository has that name), `function-value` (the
  callee is a parameter, variable or expression whose value is not known), `module-not-found` (an import that should be
  in the repository and is not, or that several files match).

An ambiguous call with one target stays ambiguous: one known implementation is not proof.

`resolved` means nothing else can run, and `external` that nothing in the repository can, assuming the following, none
of which is seen: `setattr`; a write through a receiver of unknown type or under a computed key; replacing a module's or
class's attribute from outside (a test's monkeypatch); JavaScript's `Object.assign` and `Object.defineProperty`, onto an
object or a prototype; a write to the global object through a parameter or `Object.assign`; a constructor that returns
another object; an alias that only a build tool's own configuration defines and that is a valid package name; and an
outside decorator that swaps the function. A conditional definition that shadows a builtin is taken as the definition,
and a value declared as a class or interface (Go, TypeScript), a cast included, is taken to be of that type or a subtype.

## How calls are resolved

Each language has an extractor that turns a syntax tree into the same small model: modules, classes (bases, methods,
fields), functions (return type, return expressions), scopes (what each name may hold) and call expressions. One engine
infers what an expression is, without knowing the language:

- names through scopes, then module names, imports (followed through re-exports), then builtins and globals;
- members through a class and its bases, a field's declared type or every value assigned to it;
- a call's result from the declared return type, else from the return statements when they all agree;
- one level of collections: the element of a slice, list, array or map value.

When a name can hold several things and one of them is unknown, the answer is unknown; an empty initial value (`None`,
`null`, `nil`) is not one of them. Inference has a depth limit and
remembers each answer, so a cycle ends as unknown.

Per language:

- **Python:** `self`/`cls`, `super()`, properties, `with ... as`, relative and absolute imports. An
  absolute import takes the file in the importing file's directory (in a package, a directory with `__init__.py`, the
  search starts above the top package instead), else in the nearest directory above it, else the only file in the
  repository it matches (never for a standard library name, which is then external), else
  `module-not-found`.
- **Go:** packages by directory and every `go.mod`; `_test` packages apart; embedded structs and interfaces; an
  interface is implemented by each type that has all its methods. A type conversion is not a call.
- **JavaScript and TypeScript:** ES modules and CommonJS, `index` files, `paths` and `baseUrl` of the
  nearest `tsconfig.json` above the importing file (relative `extends` inside the repository is followed; the entries
  of a path are tried in order), constructor parameter properties, `inject(X)`, type aliases, accessors. An undeclared
  name is a global.

## Storage

Three tables in the run database, created only when a graph is stored, in the same transaction as the document
`call-graph.json`:

    definitions(id INTEGER PRIMARY KEY, language, kind, name, file, line, end_line)
    calls(id INTEGER PRIMARY KEY, caller_id, file, line, column, callee, outcome, reason)
    call_targets(call_id, target_id, PRIMARY KEY (call_id, target_id)) WITHOUT ROWID

- `kind` is `function`, `method`, `class` or `module`. `name` is qualified in its file: `Class.method`,
  `outer.inner`, `<module>` for code outside any function, `<anonymous>` in place of a missing name.
- A constructor call targets the constructor when the repository defines one, else the class.
- `line` and `column` are 1-based and point at the called name. `callee` is that name alone, null when the callee is
  another expression. No other source text is stored, so no secret is copied.
- Only `callee` and `reason` may be null. Indexes: `calls(caller_id)`, `call_targets(target_id)`.

`call-graph.json` (new schema `call-graph.schema.json`, `schema_version` `1.0.0`) has the shared header (`run_id`,
`target`, `ref`), the counts per language (files, definitions, calls by outcome), every file left out with the reason
(`too-large`, `unreadable`, `minified`, `too-deep`) and every file with syntax errors, whose calls may be incomplete.

The tables are part of the contract `run-database.md`. Adding them does not change the layout number: an older plugin
ignores them. `runfiles.py` stays the only code that opens the database: it owns the three `CREATE` statements, checks
them by name as it does the views, and its storing function takes the rows as an optional argument. A second build in
the same run is refused, like `depscan.json`. A joined run whose working tree has changed is refused by the existing
`refuse_changed_tree`.

`run-database.md` gains three queries, tested against the fixture repository, with example rows:

1. The definition and the calls at a `file:line`.
2. All callers of a function, direct and indirect, as the set of call edges. It collects ids with `UNION`, so it ends
   on cycles.
3. The calls on any path from one function to another: the edges both reachable from the first and leading to the
   second.

It also says what the graph cannot show:

- **No callers does not mean entry point.** A route handler or a callback has none, because functions passed as values
  and framework wiring are not calls.
- An answer about a function is incomplete when an unresolved call has its name as `callee`. Any
  `function-value` call, and any file left out or with syntax errors, may hide more.
- An edge from an `ambiguous` call is a possibility, not a fact; the queries return the outcome with each edge.

## The skill

`/discover:call-graph [path] [--ref <branch>] [--run <id>]` opens or joins a run, runs `callgraph.py --run <id>`, and
replies with the counts per language, what they mean, the database path and where the queries are. It reads
`scan_root`, so `--ref` works.

`callgraph.py` needs `uv`: tree-sitter is a compiled third-party package, and there is no plain `python3` fallback.
Without it the skill stops and says so. Versions are pinned exactly in the script's header, and the test environment
uses the same ones.

## Limits and trust

- The files are those of the shared repository walk, minus unsafe links, files over 2 MB and `*.min.*` files.
- The source is untrusted: nothing in it is executed or imported, `tsconfig` and `go.mod` are read as text, and a path
  they name is only looked up among the walked files. A file whose syntax tree is nested more than
  1,000 levels deep is left out as `too-deep`, and the rest continues.
- `shortcut: the whole graph is held in memory; upgrade when a repository of over 10,000 source files needs it`.

## Done when

1. Every reason has a test where the engine decides it, and every language rule above has one in its language.
2. For Go and TypeScript, compared with the compilers again on the three repositories: a named target is wrong in at
   most 1 of 1,000 calls and "external" in at most 1 of 200. For Python, targets are compared with the calls observed
   while this repository's test suite runs, with the same limit for a named target. The measured shares replace the
   table above and go into the contract as what to expect.
3. The queries in `run-database.md` run and answer correctly on the worked example.
4. The skill works on this repository in a real run, and the five checks pass.

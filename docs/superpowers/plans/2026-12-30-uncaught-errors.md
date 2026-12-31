# Uncaught dependency errors: implementation plan

Spec: `docs/superpowers/specs/2026-12-30-uncaught-errors-design.md` (approved; it wins over this plan). Issue: #204.
Branch: `feat/204-uncaught-errors`. Paths below are under `discover/scripts/` unless they start elsewhere.

## Global constraints

- Run everything with `uv run`. No new dependency. Plain `python3` scripts stay standard library only.
- Do not change any row of `definitions`, `calls` or `call_targets`, `LAYOUT`, or any plugin or contract version.
- Repository content is data: store only names, package names, fates and lines, never source text.
- When the syntax is not one the spec's fate table names, the fate is `unclear`. Never default to `caught`.
- Tests are table-driven in the style of the file they join. Test code stays under 1.5 times the product code.
- Implementers run the focused tests of their task plus `ruff check` and `ruff format --check`. The main session runs
  the five checks after each merge, one full pytest run at a time (two overlapping runs hang).

## Task 1: Store facts, with the Python fates

Files: `callgraphlib/model.py`, `callgraphlib/engine.py`, `callgraphlib/python.py`, `callgraph.py`, `runfiles.py`
(edit `scripts/runfiles.py`, then `uv run scripts/gen_runfiles.py`),
`discover/references/contracts/run-database.md` ("three tables", and a section on `call_facts`),
`tests/test_callgraph_store.py`, `tests/test_callgraph_python.py`.

- `model.Call` gains, last: `fate: str | None = None`, `fate_line: int | None = None` and
  `handed: tuple[tuple[int, int], ...] = ()`, the (line, column) of later calls that are given the error (Task 4).
- `Graph` gains `facts: list[tuple]` of `(call_id, package, fate, line)`. One method, `Program._facts`, makes them all
  after `_resolve`'s loop, when every outcome is known. `package` is null in this task. No row when both facts are
  null. `call_id` is the number `_resolve` gives, after conversions are removed.
- `runfiles._TABLES` gains
  `CREATE TABLE call_facts(call_id INTEGER PRIMARY KEY, package TEXT, fate TEXT, line INTEGER)`. A stored graph
  without it is still accepted. New `runfiles.read_tables(run) -> dict[str, list[tuple]] | None`: the rows of every
  call graph table by name, or None when the run lacks one of them.
- `python.py`: `_Context` gains the enclosing guards, reset for each function body and lambda. The innermost guard that
  does not always raise again decides.
- What a handler does is decided by syntax, in every language: no raise in it: it takes the error. Its last statement
  is a raise and it has no `return`, `break` or `continue`: it always raises again. Anything else: `unclear`.
- A guard is `caught` when the `try` has a handler for every error that takes it and each named handler before it takes
  it too; `contextlib.suppress` of `Exception` or `BaseException` is the same. Only named types: `unclear`.

Verify: a graph built from the same sources before and after has equal `definitions`, `calls` and `targets`.

## Task 2: The package of an outside call

Files: `callgraphlib/engine.py`, `tests/test_callgraph_{python,go,ecmascript}.py`.

- `Program._package(expr, scope) -> str | None`, asked by `_facts` only for calls whose outcome is `external`. It
  follows every expression form that wraps another (`Attribute`, `Invoke`, `New`, `TypeOf`, `Shaped`, `GenericOf`,
  `Instantiated`, `Awaited`, `PromiseOf`, `Element`, `Each`, `Caught`, `Either`, `TupleOf`, `CollectionOf`; `Item`
  takes its index from a `TupleOf`) and, through `_bindings`, names and fields, to `Import` forms whose module is
  outside. A repository function's result is followed through `declared`, else `returns`. For reason `inherited`, the
  class's outside base is followed.
- Bounded by `_DEPTH` and a set of visited `(expr, scope)`. Different packages give None.
- The name is the module as imported. Python: the first part of the dotted name, but the whole name for the standard
  library. JavaScript: without a subpath (`@scope/name`), and `node:` added to builtins. Go: the import path. A global
  such as `fetch` is `<global>.fetch`.
- It uses `evaluate` only to read; no outcome may change (same check as Task 1).

## Task 3: JavaScript and TypeScript fates

Files: `callgraphlib/ecmascript.py`, `callgraphlib/engine.py` (`_facts` only), `tests/test_callgraph_ecmascript.py`.

- Guards as in Task 1; any `catch` is for every error.
- Chains. `then`, `catch` and `finally` on a call's own chain get no facts of their own; the call they start from does.
  `.catch(f)` and `.then(a, f)` give it `caught`, with the handler rule of Task 1 when `f` is written there. Any other
  member called on a call's result (`.pipe`, `.subscribe`) makes the first call `unclear`.
- A call that may give a promise is `unclear` when it is neither awaited, returned nor chained, and a `try` does not
  guard it unless it is awaited. "May give a promise": `_result` of its value is a promise, outside or unknown, and
  its name does not end in `Sync`.

## Task 4: Go fates

Files: `callgraphlib/golang.py`, `callgraphlib/engine.py` (`_facts` only), `tests/test_callgraph_go.py`.

- A call that is the receiver of another call (`db.Where(..).First(..)`, `QueryRow(..).Scan(..)`) gets no fact and is
  marked so that Task 5 does not count it: the error surfaces at the outer call.
- The error of a call is the last name on the left of its assignment, when that is `_` (fate `ignored`) or a name
  `err`, `err...` or `...Err`. The right side may be the call or `<call>.Error`. Also `r := <call>` followed by
  `if r.Error != nil`, where `r.Error` stands for the name. A call directly in a `return` passes on. Any other form is
  `unclear`.
- Follow the name to its first use after the assignment, in the same block or the `if` it initializes. Handled forms:
  `if err != nil { ... }` and `return ..., err`. Anything else first, a reassignment included, is `unclear`.
- In the `if` body, in this order: a call named `Fatal*`, `Panic*`, `panic` or `Exit` gives `stops` at its line; a
  `return` that mentions the name passes on; a bare `return` in a function with named results is `unclear`; `caught`
  when every mention of the name is an argument of a call that is a statement of its own; else `unclear`. Those calls
  go in `handed`, and `_facts` turns `caught` into `unclear` when one of them is not `external`.

## Checkpoint: measure the fates

Before Task 5, on `tmi`, `tmi-ux` and this repository, read-only, from a script in the scratchpad that prints a
summary: outcomes equal to `main`'s; build time and database size; the share of external calls with a package; and for
the calls into real client packages (GORM, `net/http`, Angular's `HttpClient`, `requests`), the share of each fate. If
most of a repository's client calls are `unclear`, stop: Eric decides whether to add forms (RxJS `catchError` and
`subscribe` are the likely ones) or to accept it.

## Task 3.1: RxJS (decided at the checkpoint)

Files: `callgraphlib/ecmascript.py`, `callgraphlib/engine.py` if needed, `run-database.md`,
`tests/test_callgraph_ecmascript.py`.

- The rules hold for a chain on any call, an outside one or the repository's. `pipe` and `subscribe` on a call's own
  chain are links, as `then` is: no facts of their own.
- Read the chain from the call outward; the first link that decides, decides. `catchError(f)` in a `pipe`: the handler
  rule, where `throwError(...)` returned or a `throw` as the last statement raises again and passes on along the
  chain. Other operators change nothing. A `pipe` argument that is not a call of a name (a spread, a variable) is
  `unclear`.
- The end of the chain: `subscribe` with an error handler (an object with `error`, or a second function) is `caught`
  by the handler rule; `subscribe` without one is `stops` at its line; an argument that is neither a function nor an
  object literal is `unclear`. Returned (guarded or not), or awaited through `firstValueFrom` or `lastValueFrom`:
  passes to the caller, or to the `try` around the `await`. Anything else is `unclear`.
- A call returned by a function written as an argument of a flattening operator (`switchMap(() => this.api.get(u))`) errors into
  that chain, not into its caller: it gets what the rest of the chain decides, and `unclear` where that is null.

## Task 4.1: Go calls that cannot fail (decided at the checkpoint)

Files: `callgraphlib/golang.py`, `run-database.md`, `tests/test_callgraph_go.py`.

- No row for a call whose single result is used as a plain value: an argument, an operand or condition, an index, a
  composite literal's element, a `range`, or an assignment to one name that is not named like an error and that no
  `.Error` or `.Err` is read from in the function. A bare statement, `defer` and `go` stay `unclear`.
- Bring the build of `tmi` back to about 7 seconds (it is 8.9; 6.3 before Task 4).

## Task 5: `errorpaths.py`

Files: new `errorpaths.py`, new `resiliencelib/errorpaths.py`, new `tests/test_errorpaths.py`; the script lists in
`scripts/verify-marketplace.sh`, `tests/runfiles_structure.py` (`ARGUMENTS`) and `tests/test_runfiles_pipeline.py`
(`CONSUMERS`, `READER_SOURCES`, `LIBRARY_MODULES`); `resilience_evidence.py` for the shared write.

- `build_errors(synthesis, tables, scan_root) -> list[dict]`, pure but for `classify_path`: the spec's five steps, with
  the output of the spec's Contract section less the verdict fields. Sorted, so two runs give the same bytes.
- Only run-lifecycle, non-package dependencies that `build_worklist` has items for.
- Path id: `<dependency_id>/<top function's file>:<line>`; for a path that ends at `ignored` or `stops`, the line of
  that fact instead.
- `details.client_library` matches a package that equals it or continues it after a `/`.
- The CLI takes `--run` only and writes `errors.json` beside `worklist.json`, through one `resiliencelib` helper for the
  temporary-file-and-replace write that `resilience_evidence.py` then uses too. No graph, or one without `call_facts`: exit 2 with what to do.

## Task 5.1: Callbacks and interfaces (decided after the trial)

Files: `callgraphlib/{engine,golang,ecmascript,python}.py`, `callgraph.py`, `runfiles.py` (source and copies),
`run-database.md`, `resiliencelib/errorpaths.py`, and their tests.

- The table `callbacks` of the spec, filled by the extractors and stored like `call_facts`; `read_tables` wants both.
- The walk: a function with rows in `callbacks` is no top; each row is a caller with the fate of that call. An outcome
  also says whether any way is caught; through a callback a caught way becomes `unclear-caller`.
- `dispatch` calls are followed as `resolved` ones are.
- A path says what it goes through, `callback` or `interface`, for the model.
- From the review: a path's end is told apart by kind and by function, not by its line alone. The id is
  `<dependency_id>/<kind>:<file>:<line>`, with `:2` and so on for further tops on one line.

## Task 5.2: Go checks that handle the error (decided after the trial)

Files: `callgraphlib/{golang,engine}.py`, `run-database.md`, `tests/test_callgraph_go.py`.

- The body of the check by the rule decided in the spec, nested `if`, `else` and `switch` included.
- A function "can end the process" when it holds an exit, or calls one that can by a `resolved` call (Eric, after
  measuring: by any target, 8,571 of the 22,161 functions of `tmi` counted).
- An assignment in a branch of an `if` or `switch` is followed to the first use of the name after that statement.
- `_` as the last name on the left is `ignored` only when that result may be an error: not when the repository's function
  declares another type last.

## Task 6: Contract, checker and skill

Files: `discover/references/contracts/resilience.schema.json` and its example, `resiliencelib/check.py`,
`resilience_check.py`, `resilience_report.py` (its call of the checker), `discover/skills/resilience/SKILL.md`,
`docs/ARCHITECTURE.md` (resilience reads the call graph), `tests/test_resilience_{check,contract,run,skill}.py`.

- `check_documents` takes the rebuilt errors list, or None. Given a list, the contract must have `errors`; given None,
  it must not. The caller passes None when the graph has no `call_facts`, or when the contract is sealed without
  `errors`.
- The rules of the spec's Contract section, and every `cite` goes through `resolve_citation`.
- SKILL.md: the new step after the findings, with the four verdicts and their evidence, and the summary line when the
  errors were not analyzed.

## Task 7: Dependency report

Files: `deppagelib/model.py`, `deppagelib/app.js`, `tests/test_dependency_page_model.py`,
`tests/test_dependency_report.py`.

- `model.py` gives an item `errors`: null without the contract's entry, else counts by result after the precedence
  rule, the reasons with counts, and the `uncaught` and `ignored` paths. `app.js` only draws it, under the column
  "Error handling" in `protectionBlock`. All text goes in as text nodes, as today.

## Task 8: Measure the claims

On the three repositories, 30 sampled `uncaught` and `caught` claims read by hand. The figures of this and of the
checkpoint go into `run-database.md` ("What to expect"). A wrong `uncaught` claim, or a large share of named-type
handlers, goes back to Eric before the merge.

## Task 8.1: Named error types, and what the sample found

Files: `callgraphlib/{model,walker,python,engine}.py`, `resiliencelib/{errorpaths,check}.py`, `resilience.schema.json`,
the skill, `deppagelib/app.js`, `run-database.md`, and their tests.

- Fate `named` (Python): the handler that decides takes the error, but names types. An open path of kind `handler` ends
  at its line. Verdicts: `caught`, or `not_determined` with `some-error-types`.
- The package of a call through a submodule is the submodule (`urllib.request`, `http.client`), however it is imported.
- A method that only text has (`strip`, `splitlines`, `toLowerCase`) on a call's result is no client call.
- The skill says what to do with a caller the list does not have, and with a step that is not real.

## Task 8.2: Go interfaces by signature

Files: `callgraphlib/{golang,engine,model}.py`, `run-database.md`, `tests/test_callgraph_go.py`.

- A type implements an interface when it has every method, with as many parameters and results, and with types that do
  not contradict each other. A type that is not known agrees with any.

Then the sample of Task 8 again, with new claims.

## Order

Task 1, Task 2, then Task 3 and Task 4 in parallel in worktrees of their own, the checkpoint, Task 3.1 and Task 4.1 in
parallel, then Task 5 to Task 8.
Reviews: `task-reviewer` after Task 1, Task 3.1 and Task 4.1 (with Task 3 and Task 4), Task 5 and Task 6; `branch-reviewer` and `graybeard` once at the end;
`security-reviewer` once on the final diff.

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
(edit `scripts/runfiles.py`, then `uv run scripts/gen_runfiles.py`), `discover/references/contracts/run-database.md`,
`tests/test_callgraph_store.py`, `tests/test_callgraph_python.py`.

- `model.Call` gains `fate: str | None = None` and `fate_line: int | None = None`, last, compared as today.
- `Graph` gains `facts: list[tuple]` of `(call_id, package, fate, line)`; `package` is null in this task. No row when
  both facts are null. `call_id` is the number `_resolve` gives, after conversions are removed.
- `runfiles._TABLES` gains
  `CREATE TABLE call_facts(call_id INTEGER PRIMARY KEY, package TEXT, fate TEXT, line INTEGER)`. A stored graph
  without it is still accepted. New `runfiles.read_tables(run) -> dict[str, list[tuple]] | None`: the rows of every
  call graph table by name, or None when the run lacks one of them.
- `python.py`: `_Context` gains the enclosing guards, reset for each function body and lambda. Fates as in the spec:
  bare, `Exception` and `BaseException` handlers and `contextlib.suppress`; named types give `unclear`; a handler that
  always raises passes on; one that raises on some paths gives `unclear`. An outer `caught` wins over an inner
  `unclear` only when the inner handler is one for named types that never raises or always raises.

Verify: a graph built from the same sources before and after has equal `definitions`, `calls` and `targets`.

## Task 2: The package of an outside call

Files: `callgraphlib/engine.py`, `tests/test_callgraph_{python,go,ecmascript}.py`.

- `Program._package(expr, scope) -> str | None`, asked only for calls whose outcome is `external`. It follows
  `Attribute.value`, `Invoke.callee`, `New`, `TypeOf`, `Shaped`, `Awaited`, `PromiseOf`, `Item`, `Element`, `Each`,
  `Caught`, `Either` and, through `_bindings`, names and fields, to `Import` forms whose module is outside. A
  repository function's result is followed through `declared`, else `returns`.
- Bounded by `_DEPTH` and a set of visited `(expr, scope)`. Different packages give None.
- The name is the module as imported. Python: the first part of the dotted name, but the whole name for the standard
  library. JavaScript: without a subpath (`@scope/name`), and `node:` added to builtins. Go: the import path. A global
  such as `fetch` is `<global>.fetch`.
- It uses `evaluate` only to read; no outcome may change (same check as Task 1).

## Task 3: JavaScript and TypeScript fates

Files: `callgraphlib/ecmascript.py`, `callgraphlib/engine.py` (the promise rule only), `tests/test_callgraph_ecmascript.py`.

- Guards as in Task 1: any `catch` takes everything; the always and sometimes rethrow rules are the same.
- `.catch(f)` and `.then(a, f)` on the call's own chain: `caught`, with the same rethrow rules when `f` is written there.
- `return f()` inside a `try` of an async function, without `await`, is not guarded by that `try`.
- A call neither awaited, returned nor chained is `unclear` when it may give a promise: its outcome is not `resolved`,
  or its target is async. A callee whose name ends in `Sync` gives none.

## Task 4: Go fates

Files: `callgraphlib/golang.py`, `callgraphlib/engine.py` (the handed-on rule only), `tests/test_callgraph_go.py`.

- The error of a call is the last name on the left of its assignment, when that is `_` (fate `ignored`) or a name
  `err`, `err...` or `...Err`. A call directly in a `return` passes on. Any other form is `unclear`.
- Follow the name to its first use after the assignment, in the same block or the `if` it initializes. Handled forms:
  `if err != nil { ... }` and `return ..., err`. Anything else first, a reassignment included, is `unclear`.
- In the `if` body: a call named `Fatal*`, `Panic*`, `panic` or `Exit` gives `stops` at its line; else a `return` that
  mentions the name passes on; else the name given to a call that is not `external` gives `unclear`; else `caught`.
  Whether a call is external is known only in `_resolve`, so the walker hands that call over with the fate.

## Task 5: `errorpaths.py`

Files: new `errorpaths.py`, new `resiliencelib/errorpaths.py`, new `tests/test_errorpaths.py`.

- `build_errors(synthesis, tables, scan_root) -> list[dict]`, pure but for `classify_path`: the spec's five steps, with
  the output of the spec's Contract section less the verdict fields. Sorted, so two runs give the same bytes.
- Only run-lifecycle, non-package dependencies that `build_worklist` has items for.
- Path id: `<dependency_id>/<top function's file>:<line>`; for a path that ends at `ignored` or `stops`, the line of
  that fact instead.
- The CLI follows `resilience_evidence.py` (arguments, errors, atomic write) and writes `errors.json` beside
  `worklist.json`. No graph, or one without `call_facts`: exit 2 with what to do.

## Task 6: Contract, checker and skill

Files: `discover/references/contracts/resilience.schema.json` and its example, `resiliencelib/check.py`,
`resilience_check.py`, `resilience_report.py` (its call of the checker), `discover/skills/resilience/SKILL.md`,
`docs/ARCHITECTURE.md` (resilience reads the call graph), `tests/test_resilience_{check,contract,run,skill}.py`.

- `check_documents` takes the rebuilt errors list, or None when the run's graph has no `call_facts`. A draft needs
  `errors` when the list is given; a sealed contract without `errors` passes; `errors` without a list is refused.
- The rules of the spec's Contract section, and every `cite` goes through `resolve_citation`.
- SKILL.md: the new step after the findings, with the four verdicts and their evidence, and the summary line when the
  errors were not analyzed.

## Task 7: Dependency report

Files: `deppagelib/model.py`, `deppagelib/app.js`, `tests/test_dependency_page_model.py`,
`tests/test_dependency_report.py`.

- `model.py` gives an item `errors`: null without the contract's entry, else counts by result after the precedence
  rule, the reasons with counts, and the `uncaught` and `ignored` paths. `app.js` only draws it, under the column
  "Error handling" in `protectionBlock`. All text goes in as text nodes, as today.

## Task 8: Measure

On `tmi` (Go), `tmi-ux` (TypeScript) and this repository, read-only and from a script in the scratchpad that prints a
summary: outcomes equal to `main`'s; build time and database size; the share of external calls with a package and of
each fate; and 30 sampled `uncaught` and `caught` claims read by hand. The figures go into `run-database.md` ("What to
expect"). A wrong `uncaught` claim, or a large share of named-type handlers, goes back to Eric before the merge.

## Order

Task 1, then Task 2, Task 3 and Task 4 in parallel, each in its own worktree (they touch separate parts of
`engine.py`), then Task 5, Task 6, Task 7 and Task 8. Reviews: `task-reviewer` after Task 1, Task 4, Task 5 and
Task 6; `branch-reviewer` and `graybeard` once at the end; `security-reviewer` once on the final diff.

# Where a failing dependency's error is caught by nothing

Status: draft, awaiting Eric's approval. Design calls below are the agent's unless marked (Eric).
Issue: #204. Builds on the run database (#211) and the call graph (#213).

## Why

The resilience contract lists the handling that was found. "None found" is not "uncaught": a distant caller or the
framework may catch the error. This adds the missing claim, with evidence, and never makes it by default.

**Goals**

1. For each run-time dependency, say where its failure ends a request, job or process with nothing catching it.
2. Keep caught, uncaught, ignored (Go) and not determined apart. What cannot be followed is never uncaught.
3. Show the result in the dependency HTML report.

**Non-goals:** other languages, the `report:project` and `resilience.html` pages, suggesting fixes, and errors that do
not come from a dependency.

## Decisions

- (Eric) An error that only a framework's built-in handler catches is uncaught. Only handlers in the repository count.
- (Eric) Each uncaught result says what stops: the request, the job or the process.
- (Eric) Not determined is for a path that cannot be followed, or a registered handler whose code cannot be seen.
- (Eric) A script decides what syntax can prove and follows the callers in the call graph. The model reads only the
  tops of the open paths and confirms each uncaught claim.
- (Eric) Every call into a dependency's client package counts, not only the cited lines. When dependencies share a
  package, a call is tied to one only where the evidence shows which.
- (Eric) Go has two results: `ignored` (the error is dropped at the call or at a caller it is returned to), and
  `uncaught` when it reaches `log.Fatal*`, `panic` or `os.Exit` (stops: the process).

## Results

| Result | Claimed when |
|---|---|
| `uncaught` | One path of `resolved` calls leads from the dependency call to an entry point, no handler is on it, and the model confirmed the path and the entry point |
| `ignored` | Go only: on such a path the error is dropped |
| `caught` | Every path ends at a handler, and nothing hides a path: no `ambiguous` caller left open, no `unresolved` call of a name on the path |
| `not_determined` | Anything else, with a reason |

One open path is enough for `uncaught`, so an unseen caller cannot make that claim wrong. It can make `caught` wrong,
so `caught` needs all paths. A dependency can have calls of every result.

Reasons for `not_determined`: `ambiguous-caller`, `hidden-caller` (an unresolved call has the function's name),
`narrow-handler`, `unclear-use`, `shared-package`, `unseen-handler`, `not-an-entry-point`, `limit`, `no-client-call`
(no call into a client package was found), `unscanned-language`, `no-call-graph`.

## What the call graph gains

Two tables, stored with the graph. The existing tables, outcomes and measured accuracy do not change.

    call_packages(call_id, package, PRIMARY KEY (call_id, package)) WITHOUT ROWID
    call_errors(call_id INTEGER PRIMARY KEY, fate, line)

- `call_packages`: the outside packages an `external` call may go to, as imported (`requests`, `github.com/jackc/pgx/v5`).
  A separate lookup follows the callee's expression through names, fields, results and declared types to its imports.
  It changes no inference. No row means the package is not known.
- `call_errors`: what the calling function does with an error of this call; `line` is the handler or the use.
  No row means the error passes to the caller.

| `fate` | Python, JavaScript, TypeScript | Go |
|---|---|---|
| `caught` | Inside a `try` whose handler takes every error and does not raise again | Checked, and neither returned nor fatal |
| `narrow` | Only handlers for named types enclose it | |
| `ignored` | | Assigned to `_` |
| `stops` | | Checked, then `log.Fatal*`, `panic` or `os.Exit` |
| `unclear` | A handler that raises on some paths; a promise neither awaited nor returned | Any other use, such as a bare call statement or a stored error |

- "Every error" is a bare `except`, `except Exception` or `BaseException`, any JavaScript `catch`, `.catch(...)` on
  the call's own chain, and `contextlib.suppress` of those types.
- A handler that always raises again passes the error on. Code in a handler, an `else` or a `finally` is not guarded
  by its own `try`.
- In Go, "returned" means the error or a value made from it is in a `return` of the function.

## Following the errors

`errorpaths.py --run <id>` (plain `python3`) reads the synthesis and the graph through `runfiles.py` and writes a
worklist to the run's scratch directory.

1. **Client packages.** The packages of the external calls on the dependency's cited source lines. A standard library
   package counts only from a short list of ones that reach outside the process (`net/http`, `database/sql`, `socket`,
   `urllib`, `smtplib`, `node:http`, ...).
2. **Calls.** Every first-party call into those packages. A package of several dependencies ties a call to the one
   whose evidence cites that call's file and no other's; else `shared-package` for each.
3. **Walk.** Up from each call through `call_targets`, applying `call_errors` at each caller. Each function is visited
   once per dependency, so a cycle ends.
4. **Output.** Per dependency: counts by result and reason, and the open paths, grouped by top function, with one
   shortest path of `file:line` each.

`shortcut: at most 20 top functions per dependency and 200 per run go to the model; the rest are "limit". Raise them
when a real repository has more`.

## What the model does

In `discover:resilience`, after the worklist of findings. If the run has no call graph, the skill invokes
`discover:call-graph` by name; if that fails, every dependency is `no-call-graph`.

For each open path, read the functions on it and the place that registers the top one, then record one of:

- `uncaught`, with the entry point's `file:line` and what stops;
- `caught`, citing a handler or middleware written in the repository;
- `not_determined`: `unseen-handler`, `not-an-entry-point`, or a script reason that reading did not settle.

A decorator or wrapper on the path that may catch the error is read the same way. The model may settle a
`narrow-handler` or `unclear-use` path only by citing the line that decides it, with `confidence: low`.

## Contract

`resilience.schema.json` gains an optional `errors` array; `contract_version` stays `1.0.0`. One entry per dependency
that has findings:

    {"dependency_id", "packages": [...],
     "calls": {"caught": n, "uncaught": n, "ignored": n, "not_determined": n},
     "reasons": {"<reason>": n},
     "paths": [{"result": "uncaught" | "ignored", "call": "file:line", "via": ["file:line", ...],
                "entry": "file:line", "stops": "request" | "job" | "process" | null, "confidence": "high" | "low"}]}

`resilience_check.py` requires `errors` in a new contract and refuses: a path the worklist does not have, `uncaught`
without `entry` and `stops`, counts that do not add up to the worklist's calls, and an unknown dependency or reason.

## Report

The error handling details of a dependency show one line per result: "Uncaught: stops the request", with the call, the
path and the entry point; "Ignored"; and "Not determined", with the reasons in plain words. The column's status and the
filters do not change. A contract without `errors` shows the page as it is today.

## Limits

- Errors raised by code that no call shows (a property, an operator, iterating a query result) are not followed.
- A Python context manager other than `suppress`, or a `finally` that returns, may swallow an error unseen by the
  script. The model sees it when it confirms the path.
- Thread, task and goroutine boundaries are not calls: the path ends there and the model judges the top.

## Done when

1. Each fate has a test in each language it applies to; each result and reason has one through `errorpaths.py`.
2. On three real repositories, 30 sampled `uncaught` and `caught` claims are read by hand: no `uncaught` claim is
   wrong, and at most one `caught` claim is. The share of `not_determined` and of external calls with a known package
   goes into `run-database.md`.
3. The call graph's outcomes on those repositories are the same as before.
4. The dependency report shows the results on the worked example, and the five checks pass.

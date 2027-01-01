# Where a failing dependency's error is caught by nothing

Status: approved (Eric, 2026-12-30). Design calls below are the agent's unless marked (Eric).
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
  open paths and their tops, and confirms each uncaught or ignored claim.
- (Eric) Every call into a dependency's client package counts, not only the cited lines. When dependencies share a
  package, a call is tied to one only where the evidence shows which.
- (Eric) Go has two results: `ignored` (the error is dropped at the call or at a caller it is returned to), and
  `uncaught` when it reaches `log.Fatal*`, `panic` or `os.Exit` (stops: the process).
- (Eric, at the checkpoint) RxJS is understood: `catchError`, a returned observable, and `subscribe` with or without an
  error handler. Measured before that, 22 of 25 `HttpClient` calls of `tmi-ux` were `unclear`.
- (Eric, at the checkpoint) A Go call that shows no sign of an error is left out of the count: one whose single result
  is used as a plain value (an argument, a condition, or a variable that is not named like an error and that no
  `.Error` or `.Err()` is read from). A bare statement, which drops the result, stays `unclear`.
- (Eric, after the trial of the path script) An error that leaves a function written as an argument of a call is taken
  to come out of that call, and is followed on. The helper may swallow it, so a way that then ends at a handler is not
  determined, never caught. In Go only for a function that returns an error, given to a call whose result is used as
  one. Before that, 217 of the 415 GORM calls of `tmi` that pass their error on ended at such a function.
- (Eric, after the same trial) Calls through an interface (`ambiguous`, reason `dispatch`) are followed, as the graph
  lists every implementation. The model checks that the implementation is the one used before it confirms a claim. A
  guess by name (`name-only`, `several-values`) is not followed.
- (Eric, after the trial of callbacks and interfaces) In Go a checked error is `caught` when the check only compares it,
  or gives it, or an error made from it, to functions, on every path. It stays `unclear` when it is stored in a variable
  from outside the check, a field, a list or a channel, or when a function of the repository it is given to can end the
  process. That is followed through `resolved` calls only, though every target of the call that is given the error is
  judged: counted by any target, 8,571 of the 22,161 functions of `tmi` could end the process (Eric, after measuring).
  A function that stores the error it is given is a limit, and so is an exit reached only through an interface or an
  uncertain call further down. Before that, an unclear check further up held back
  367 of the 558 GORM calls of `tmi`; most only log the error or answer the request with it.
- (Eric, after 30 sampled claims) A Python handler that names error types ends an open path of the kind `handler`. The
  model reads it: `caught` when the named types cover the errors that the call can raise, else `not_determined` with
  the reason `some-error-types`. Before that, all 101 `unclear-handling` results of this repository were such handlers.
- (Eric, after the same sample) The call graph compares method signatures, not only names, when it matches Go types to
  interfaces. In doubt a type still matches. This is the one change to the existing tables: `call_targets` and the
  outcomes that follow from it, for Go only, with the accuracy measured again. Before that, 11 of the 17 interface
  paths of `tmi`'s GORM calls were false.

## Results

| Result | Claimed when |
|---|---|
| `uncaught` | `resolved` or `dispatch` calls, or a callback, lead from the dependency call to an entry point, or in Go to a line that stops the process, with no handler on the way, and the model confirmed it |
| `ignored` | Go only: the error is dropped, at the call or at a caller it is returned to, and the model confirmed that it is an error |
| `caught` | Every path ends at a handler, and no caller is unclear |
| `not_determined` | Anything else, with a reason |

When a call has several paths, the first of `uncaught`, `ignored`, `not_determined`, `caught` that applies is its
result. One open path is enough for `uncaught`, so an unseen caller cannot make that claim wrong; `caught` needs all
paths.

Reasons for `not_determined`: `unclear-caller` (an `ambiguous` call other than `dispatch` reaches the function, an
`unresolved` one has its name, or a handler lies beyond a callback), `unclear-handling`, `shared-package`, `unseen-handler`,
`not-an-entry-point`, `not-an-error` (the model's, for a path of kind `ignored` whose dropped value is no error),
`some-error-types` (the model's, for a path of kind `handler`), `limit`, and `no-client-call` (no call into a client package was found; the item's `unscanned_language` says when that
is why).

## What the call graph gains

Two tables, stored with the graph. The existing tables, outcomes and measured accuracy do not change, except for Go's
interfaces, which are matched by signature (Decisions).

    call_facts(call_id INTEGER PRIMARY KEY, package, fate, line)

- `package`: the outside package an `external` call goes to, as imported (`requests`, `github.com/jackc/pgx/v5`). Null
  when it is not known or the candidates disagree. A separate lookup follows the callee's expression to its import. It
  builds on the engine's `_bindings`, which answers names, attributes and imports; results and declared types need new
  recursion, with the same depth limit. It changes no inference.
- `fate`: what the calling function does with an error of this call; `line` is the handler or the use. Null means the
  error passes to the caller. A call with neither fact has no row.

| `fate` | Python, JavaScript, TypeScript | Go |
|---|---|---|
| `caught` | Inside a `try` whose handler takes every error and does not raise again | Checked, and on every path only compared or given, itself or an error made from it, to functions |
| `named` | Python: a `try` with handlers for named types only, none of which raises or ends the process | |
| `ignored` | | Assigned to `_` |
| `stops` | `subscribe` without an error handler: the error ends there, caught by nothing | Checked, then given to a call named `Fatal*`, `Panic*`, `panic` or `Exit`, whatever the receiver, or followed by one |
| `unclear` | A handler that raises on some paths; a promise neither awaited nor returned | Any other use, such as a bare call statement, an error stored outside the check, or one given to a function of the repository that can end the process |

- "Every error" is a bare `except`, `except Exception` or `BaseException`, any JavaScript `catch`, `.catch(...)` on
  the call's own chain, and `contextlib.suppress` of those types.
- A handler that always raises again passes the error on. Code in a handler, an `else` or a `finally` is not guarded
  by its own `try`.
- In Go, "returned" means the error, a value made from it, or in a function whose last result is an `error` any other
  value than `nil` in that place, is in a `return` of the function. The failure leaves the function either way, as it
  does when a Python handler raises another exception.

    callbacks(definition_id, call_id, PRIMARY KEY (definition_id, call_id)) WITHOUT ROWID

A row says that the function `definition_id` is written as an argument of the call `call_id` and that its error may come
out of that call: in Go as decided above; in Python, JavaScript and TypeScript when the call is awaited or returned, or
is no promise and not a statement of its own. Any other function given to a call (`setTimeout`, an event handler) has no
row and stays the top of its path.

## Following the errors

`errorpaths.py --run <id>` (plain `python3`) reads the synthesis and the graph through `runfiles.py` and writes a
worklist to the run's scratch directory. A graph without `call_facts` exits 2 with "start a new run".

1. **First-party only.** Calls and callers in files that `depscanlib/pathclass.py` does not class as `first-party`
   (tests, for example) are dropped. Up to half the functions of the measured repositories also have a test caller.
2. **Each function once.** What becomes of an error that leaves a function does not depend on the dependency: work out
   each function's outcome and open tops over the graph, repeating until stable for cycles. `ignored` and `stops` end
   a path where they are.
3. **Client packages.** The service contract's `details.client_library` when it matches a package in the graph. Else
   the packages of the external calls on the dependency's cited source lines, where a standard library package counts
   only from a short list of ones that reach outside the process (`net/http`, `database/sql`, `socket`, ...).
4. **Client calls.** Every call into those packages looks up its own fate, then its function's outcome. A service owns
   the calls over the `network`, `security` and `config` records that a `relates_to` edge ties to it: a package
   that both have counts for the service only, and the record's entry names the service in `counted_at` (decided by
   Eric, 2027-01-01, #220: a full run records one system in several categories, which left almost every call
   `shared-package`). The agent's, in #221: the edge counts in either direction, and for that package the files those
   records cite count as the service's, so a file that another service cites too is then `shared-package`.
   A package of several dependencies otherwise ties a call to the one whose evidence cites that call's file and no
   other's; else it is `shared-package` for each.
5. **Output.** Per dependency: the open paths, one per top function, each with an id and the shortest path as
   `file:line` steps; and the calls in groups that share the same open paths and the same `rest`, the result that holds
   when no open path turns out `uncaught` or `ignored`.

`shortcut: at most 150 open paths per dependency and 200 per run go to the model; the rest are "limit". Raise them when
a real repository has more`.

It was 20 until the second sample: `tmi`'s GORM calls have 22 dropped errors, of which one was listed. It was 50 until
#221 (raised by Eric, 2027-01-01): 41 of the 559 GORM calls were `limit`; they need 112 paths, and the whole run 157.
Ends in files with the same content count as one path, shown in the first copy that the dependency's calls reach (#219):
plugins that carry copies of a script used up the places. Following the errors stops with an error after 300 seconds or
2 GiB, as building the graph does.
Paths that can turn out `uncaught` or `ignored` come first, then those that end at a handler that names types.

## What the model does

In `discover:resilience`, after the findings. If the run has no call graph, the skill invokes `discover:call-graph` by
name. If that fails, the contract has no `errors` and the summary says that errors were not analyzed.

For each open path, read the functions on it and the place that registers the top one, and give one verdict:

- `uncaught`, citing the entry point (or the line that stops the process), with what stops;
- `ignored`, citing the line that drops the error;
- `caught`, citing a handler, middleware or decorator written in the repository;
- `not_determined`, with `unseen-handler`, `not-an-entry-point`, `not-an-error` or `some-error-types`.

The model does not judge what the script left as `not_determined`.

## Contract

`resilience.schema.json` gains an optional `errors` array; `contract_version` stays `1.0.0`. One entry per dependency:

    {"dependency_id", "packages": [...], "counted_at": ["<service id>", ...],
     "groups": [{"calls": n, "paths": ["<path id>", ...], "rest": "caught" | "not_determined", "reason": null}],
     "paths": [{"id", "through": ["callback" | "interface"], "kind": "top" | "ignored" | "stops" | "handler", "steps": ["file:line", ...],
                "result", "reason": null, "cite": "file:line", "stops": "request" | "job" | "process" | null}]}

Everything but `result`, `reason`, `cite` and `stops` is copied from the worklist, and the report does the adding.
`counted_at` is there only when a service has calls of this record; `groups` is empty when it has all of them.
`kind` says what the last step of a path is: a function nothing calls, the line that drops the error or stops, or a
handler for some error types.
`resilience_check.py` requires `errors` in a draft when the run's graph has `call_facts`; a sealed contract without it
still passes, also when the graph was built after it. It refuses a copied value that differs, a path without a verdict,
`uncaught` without `stops`, and an unknown reason. It refuses `uncaught` on a path of kind `ignored`, `ignored` on one of
kind `stops`, `uncaught` and `ignored` on one of kind `handler`, `not-an-error` on any kind but `ignored` or without a
`cite`, and `some-error-types` on any kind but `handler` or not cited at the last step.

## Report

A block of its own, after the protection found in the code, shows one line per result: "Uncaught: stops the request", with the call, the
path and the entry point; "Ignored"; and "Not determined", with the reasons in plain words. It says "of the N calls
found", and for a record with `counted_at` which service counts the calls. The column's status and the filters do not
change. A contract without `errors` shows the page as it is today.

## Limits

- Errors raised by code that no call shows (a property, an operator, iterating a query result) are not followed.
- A Python context manager other than `suppress`, or a `finally` that returns, may swallow an error unseen by the
  script. The model sees it when it confirms the path.
- A client call whose receiver has no known type (`def f(session): session.query()`) is not found, so a dependency can
  have more calls than are shown.
- Callers in generated or vendored code are not looked at, as tests' are not: a function only they call is a top.
- A function passed by name (`retry(fetch)`) has a caller the script does not see. This can make `caught` wrong.
- Thread, task and goroutine boundaries are not calls: the path ends there and the model judges the top.
- Ends in copies of a file count as one path by that file alone. When the calls that reach the copies go through files
  that differ, only a way to the first copy is shown, and `through` is of the ways to it.
- Errors of types that a handler does not name go on upward and are not followed there.

## Done when

1. Each fate has a test in each language it applies to; each result and reason has one through `errorpaths.py`.
2. On three real repositories, 30 sampled `uncaught` and `caught` claims are read by hand: no `uncaught` claim is
   wrong, and at most one `caught` claim is. The share of `not_determined` and of external calls with a known package
   goes into `run-database.md`.
3. The call graph's outcomes on those repositories are the same as before, except for what follows from matching Go
   interfaces by signature (Decisions).
4. The dependency report shows the results on the worked example, and the five checks pass.

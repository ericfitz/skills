---
name: run
description: Run a CATS fuzzing campaign against this repo's configured server and spec. Use when asked to fuzz the API, run CATS, or start a security fuzzing campaign.
---

# test-api-fuzzing:run

Dispatches the bundled `cats-run` subagent (`${CLAUDE_PLUGIN_ROOT}/agents/cats-run.md`)
to execute one full fuzzing campaign, then reports its summary.

**No-subagent fallback:** If your harness cannot dispatch subagents (no Task
tool), do the worker's job inline: read
`${CLAUDE_PLUGIN_ROOT}/agents/cats-run.md` and execute the campaign yourself,
following it exactly. Same output contract (the compact summary).

## Before dispatching

If `.local/cats/config.yaml` is missing, `cats_tool.py` exits 2 with
"No .local/cats/config.yaml for <root>. Run /test-api-fuzzing:init to create one." — check for
the file yourself first (at the git top level, the main checkout's in a linked worktree that has none), and if
it's missing, point the user at `/test-api-fuzzing:init` instead of dispatching the agent.

## Dispatch

Run the `cats-run` agent **in the background** — a real campaign runs the
full CATS fuzzer against every configured path and typically takes
**30-40 minutes**. Tell the user this up front so they aren't left wondering
why nothing has returned yet.

Pass through any flags the user asked for (identity, path filter, rate limit,
blackbox mode, skip-seed, skip-parse, allow-port-forward, no-prune); the
agent only forwards flags it's explicitly given, so be specific.

## Server path check

Before ever touching the network, `checks()` inspects the process table for a
`kubectl port-forward` bound to the configured `server:`'s local port
(loopback URLs only). A userspace forward silently drops requests under load
(observed ~46% loss as connection-error codes 953/999 in a real campaign
against this repo), and those errors get absorbed by the `CONNECTION_ERROR_999`
false-positive rule — so the run *looks* clean while most of the API was
never actually reached. If a forward is detected and not explicitly allowed,
`run` fails this check before fuzzing starts, naming the forward's command
line and the fix: point `server:` at a directly reachable endpoint (e.g. a
NodePort), or pass `--allow-port-forward` / set `allow_port_forward: true` in
`config.yaml` if the forward is genuinely fine for this repo.

## On completion

**Don't key off exit code 2 alone** — `run` exits with CATS's own exit code
verbatim on a completed campaign, and CATS is free to use 2 for its own
reasons. Exit code **3** is different: it means the campaign ran to
completion but is **invalid** (see "Validity gate" below), not that CATS
itself failed. Use what actually printed to tell these apart:

- **A library error** (missing config, a failed preflight check — spec not
  found, `cats` not on PATH, invalid rules file, server not reachable, a
  disallowed kubectl port-forward — or a failed `seed`/`pre_run` hook) prints
  a single message to **stderr** and prints **no run summary at all** (no
  `run_id:`/`db:`/"Results by type" block). Report that message **verbatim**
  and stop. Do not guess at a fix, do not retry, do not edit the user's hook
  to paper over the failure — the message already says what's wrong and (for
  config issues) points at `/test-api-fuzzing:init`.
- **A completed campaign** always prints the full run summary first,
  regardless of what exit code CATS itself returns. If the agent's report
  includes run_id/db/counts, the campaign ran to completion — report that
  summary, then point the user at `/test-api-fuzzing:analyze` to triage the true
  positives it found (unless the run is invalid — see below).

## Validity gates

A campaign can run to completion and still be worthless. There are three ways
that happens, and `run` checks for all of them after every completed campaign:

| gate | config key (default) | what it means |
|---|---|---|
| **transport** | `max_connection_error_pct` (1.0%) | tests failing with a connection error (CATS pseudo-codes 953/999) — the requests never reached the API |
| **credential** | `max_unauthenticated_pct` (5.0%) | tests getting an **unexpected** 401 (CATS result `error` or `warn`, not ruled a false positive) — the campaign lost its bearer token partway through and the rest of the run only exercised the unauthenticated path |
| **fixture** | `cats.fixtures` (unset = gate off) | a seeded fixture the campaign depends on no longer exists at the end of the run — the campaign DELETEd its own test data, so every later test nested under that fixture ran against a 404 |

The fixture gate is not a percentage. One dead anchor silently invalidates
every path beneath it, so a single death fails the run.

### The pattern behind all three: the campaign sabotaging itself

Every one of these gates exists because a campaign destroyed its own ability to
keep testing, **while still reporting as complete**. That is the failure mode to
be suspicious of, and it generalizes past these three. When triaging any
surprising result, ask whether the fuzzer did something to the system that
invalidated the rest of its own run:

- **Revoking its own credential.** A self-logout endpoint blacklists the very
  bearer token the campaign authenticates with. Everything after that point is
  a 401 against an unauthenticated path.
- **Deleting its own fixtures.** DELETE on `/things/{id}` where `{id}` came from
  refData consumes the seeded fixture, and because CATS walks paths in lexical
  order the anchor is usually fuzzed *before* everything nested under it.
- **Mutating its own identity.** A successful PATCH/DELETE against the fuzzing
  user's own account has the same effect as a logout. Point destructive
  user/admin routes at a dedicated throwaway account, never the identity in use.
- **Exhausting a shared budget.** Rate limits, quotas, and lockout counters
  consumed early make later tests fail for reasons that have nothing to do with
  the endpoint under test.
- **Poisoning shared state.** A fuzzer that writes an invalid value into a
  config or cache other endpoints read will make those endpoints fail
  independently of their own correctness.

The tell is always the same shape: **findings that cluster by *when* the test
ran rather than by *what* it tested.** If failures start at some test number and
never stop, suspect self-sabotage before believing the findings. Check the
result distribution by test number before concluding anything about the API.

The fixes follow a pattern too — take the destructive operation off the
resource the rest of the campaign depends on:

- give the anchor path its own **throwaway decoy** id, so a successful DELETE
  consumes the decoy while the fixture nested paths need survives;
- or put the endpoint in `cats.skip_paths` and fuzz it in its own short run,
  where destroying something at the end costs nothing.

Some 401s are expected: `BypassAuthentication` and
`EncodedAuthenticationHeaders` provoke them deliberately, and CATS records them
as `success`. The credential gate therefore counts only 401s with result `error`
or `warn` that no false-positive rule matches. After a lost token, tests that
expect any 4XX also pass on the 401, so a loss late in a run can stay under the
threshold.

If either threshold is exceeded the run is **contaminated**: its per-rule and
per-path conclusions are meaningless. `run` prints both counts/percentages,
then a `RUN INVALID` block to stderr naming every gate that failed, and exits
**3** — `latest.db` is **not** updated to point at this run, so a later
`/test-api-fuzzing:analyze` (which defaults to `--run latest`) can't accidentally analyze
it. Report the invalid run with the cause the tool printed rather than
treating it as a normal completed run.

The usual cause of a credential failure is fuzzing an endpoint that revokes
the caller's own token — a self-logout endpoint will happily blacklist the
very bearer token the campaign is authenticating with. Put those in
`cats.skip_paths` (rendered as CATS's `--skipPaths`) and fuzz them on their
own instead:

```
uv run --no-config --locked --directory "${CLAUDE_PLUGIN_ROOT}/scripts" --script "${CLAUDE_PLUGIN_ROOT}/scripts/cats_tool.py" --cwd "$PWD" run --path /me/logout
```

An explicit `--path` wins over `skip_paths`, precisely so a skipped path can
still be tested — at the end of its own short campaign, losing the token
costs nothing.

## Retention

Each run opens a resolver run for its id, and its database is
`.local/cats/results/cats-results.<run_id>.db`, roughly 1.4 GB. Nothing
removed them automatically before this — a results directory could
grow without bound. After a **successful, valid** run (same gate as the
`latest.db` update above: parsed, classified, and not contaminated), `run`
prunes old run databases, and raw reports of runs without one, down to the
`keep_runs` most recent
(`config.yaml`'s `keep_runs`, default 5), always keeping whichever one
`latest.db` points at. A run that may still be in progress is never pruned:
a run counts as finished only when its database's `run_meta.finished_at` is
set and `run` has returned (the run holds an empty marker,
`cats-results.<run_id>.running`, until it returns, because validity stats,
`latest.db` and the `post_run` hook all follow the stamp). An unfinished run,
or one whose marker is present, is kept for 24 hours after its last change or its last read
(a change is to its database, that database's `-wal` and `-shm` files, its raw
report directory, or its marker; a plain read-only open of an unfinished run
recreates the `-wal` and `-shm` files, so a read counts), so a concurrent
campaign's database survives and only a crashed run, whose marker is left
behind, ages out. A finished run is different: a reader of a finished run opens
it immutable and leaves no `-wal` or `-shm` files. Each pruned database takes its companions,
`cats-report.<run_id>.raw/` (the raw CATS report) and
`cats-report.<run_id>.html` (the HTML report), with it; a surviving run keeps
its own. Databases from before this change
(`cats-results-<YYYYMMDDTHHMMSSZ>.db`) are still pruned, in the same order
as the new ones. A failed, skipped-parse, or contaminated run never
prunes — only a run that was itself trustworthy is allowed to delete history.

If anything was pruned, the summary includes a line like:

```
Pruned 3 old run database(s), reclaimed 4.2 GB (keep_runs: 5)
```

No line is printed if pruning is enabled but nothing was old enough to
remove. Pass `--no-prune` to skip pruning for a single invocation without
changing `keep_runs`. To prune outside of a run (e.g. to reclaim space
between campaigns), use `uv run --no-config --locked --directory "${CLAUDE_PLUGIN_ROOT}/scripts" --script "${CLAUDE_PLUGIN_ROOT}/scripts/cats_tool.py" --cwd "$PWD" prune [--keep N] [--dry-run]`
directly.

A crash can leave files that retention above does not reach, so two more
cleanups run, with different gates. `run` removes the `cats-headers*` files of
earlier runs of the same target at start (they hold the bearer token), as soon
as that run is no longer alive: a run holds an exclusive lock on
`cats-run.lock` in its scratch directory while it works, and the kernel drops
it when the run dies, even when it is killed. The lock file stays in the
scratch directory after the run ends; the lock, not the file, says a run is
alive. A process that inherited the lock descriptor and outlives CATS keeps the lock, so the
run stays counted as alive until that process exits (its own lifetime, not the
24-hour rule): a held lock, a leaked process's included, keeps the earlier
run's headers file until that process exits, and no 24-hour cap applies while
the lock is held. The 24-hour rule applies only to a run without a usable lock:
it may still be in progress when any of its files, the `.running` marker
included, changed within 24 hours; a marker older than that spares nothing.
This sweep runs on every run, even with `--no-prune` or `keep_runs: 0`.

And a raw CATS report with no database (a `--skip-parse` run, or one that
failed before parse) is removed together with its HTML report once it is beyond
the `keep_runs` window, counting databases and such reports together, and it may
no longer be in progress; such a report never displaces a database from the
window. A `.running` marker whose run has neither a database nor a raw report
goes the same way. This cleanup shares the pruning gate: it is skipped by
`--no-prune`, by `keep_runs: 0`, by a run with `--skip-parse` and by a
contaminated run. The sweep prints nothing (it logs one line per removed file);
`run` prints the count of removed raw reports on its own line, and `prune` lists
them. A prune also removes a `-wal`, `-shm` or `.classifying` file whose database is gone and an
HTML report whose run has neither a database nor a raw report, once they are 24
hours old (what a prune killed midway leaves behind); a run with a `.running`
marker is never touched, and the same gate as above applies.

## Working directory

CATS itself runs with the run's scratch (`work/run/`) as its working directory,
so files it writes there (such as `replay.env.example`) are removed with the
run instead of landing in the directory the command was started from. Hooks
(`pre_run`, `seed`, `post_run`, `token_cmd`) still run in the repository root. A file
named in `cats.extra_args` must therefore be an absolute path.

---
name: exposure
description: Find which user journeys reach which run-time dependencies, by resolving each journey entry point and each dependency call site to a node in a code graph and querying the paths between them. A link is reachable, not_reached or unresolved; not_reached is never proof. Read-only. Use when a dependency model needs to say which workflows a failing dependency would break. Emits the discover:exposure contract, a synthesis copy carrying journey ids, and an HTML report.
argument-hint: "[path] [--ref <branch>] [--run <id>]"
---

# exposure

For every journey and every run-lifecycle dependency of the `synthesis`
contract, state whether the journey's entry point reaches a call site of the
dependency through the code graph. Scripts build the graph, resolve nodes,
query paths and check the output; you resolve what the scripts could not and
second-look the links the graph could not connect.

Links cover only run-lifecycle services and packages that have a loading
site. A dependency absent from `links[]` was not in the analyzed universe,
and absence is not evidence of non-exposure.

**This skill is read-only against the target.** The code graph is built in the
run and nothing is written into the target; the only files written are the run
files listed below (`graphify-out/graph.json`,
`exposure.resolution.json`, `exposure.json`, `exposure.review.json`,
`synthesis.exposure.json`, `exposure.html`), the contracts sealed in the run in
steps 2 and 3 (`synthesis.json`, `journeys.json` and whatever
`discover:journeys` seals beside it), and the `cache/last_query_stamp`
files that `graphify path` and `graphify explain` write beside whichever graph
file they are given (`<run_dir>/graphify-out/cache/` and a temporary directory).
Every file is read and written by the scripts through the run, so each is paired by
run: a file that carries another run's id is refused, naming both ids. Overlapping
runs are not supported: run one exposure session per run. `exposure.py resolve` holds an exclusive lock
(`work/exposure/resolve.lock`) while it runs, so a second concurrent `resolve` in the same run is refused. The operating
system drops the lock when the process ends, so a killed or timed-out `resolve` leaves nothing to clean up: run it again.

Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/exposure.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/exposure.example.json`
Scripts: `${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py`, `${CLAUDE_PLUGIN_ROOT}/scripts/exposure.py`,
`${CLAUDE_PLUGIN_ROOT}/scripts/exposure_report.py`, `${CLAUDE_PLUGIN_ROOT}/scripts/validate.py`

When the invoking skill asks for this contract's schema, also reply with the absolute path of `${CLAUDE_PLUGIN_ROOT}/references/contracts/exposure.schema.json`.

Run each script as `uv run --script <path> ...`; where `uv` is unavailable, `python3 <path> ...` runs the same file.
A script failure prints one `{"error": ...}` JSON object on stderr and exits 2; fix the cause it names and re-run
that step. `validate.py` exits 1 on an invalid document (printing one error per line) and
2 on a bad invocation. `graphify` is required and has no fallback.

## Usage

    /discover:exposure [path] [--ref <branch>] [--run <id>]

There is no path flag: every file the skill reads or writes is a file of the run, named by its key.

## Procedure

1. Preflight: run `graphify --version`. When it is absent or older than the
   `min_version` in `${CLAUDE_PLUGIN_ROOT}/requirements.json`, stop and print
   the install command declared there.

2. Obtain the run and its `synthesis` contract. Handed `--run <id>`, run
   `runfiles.py join [path] --run <id>` and use the `directory` and `scan_root` it prints;
   otherwise run `runfiles.py open [path] [--ref <ref>] --skill discover:exposure` and then
   `depscan.py --run <run_id>`; the tree to read is its `scan_root`. `<run_dir>` is that
   `directory`, where the six discovery envelopes and the `synthesis` contract are sealed.
   Neither writes into the repo:

       python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py join [<path>] --run <run_id>
       python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py open [<path>] [--ref <ref>] --skill discover:exposure
       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py --run <run_id>

   (`join` when handed `--run`, `open` otherwise; skip `depscan.py` when
   `runfiles.py path [path] --run <run_id> depscan.json` already prints a scan.)
   The skill reads `synthesis.json` from the run and from nowhere else. When the run has no
   sealed one (`runfiles.py path [path] --run <run_id> synthesis.json` exits 2), invoke
   `discover:synthesize` by name with `--run <run_id>` and the target. It seals its contract
   as `synthesis.json` in the run and replies with the run id, that path and a summary: use
   the sealed file as it is, and never rewrite the contract from the reply. A synthesis made
   by hand, or sealed in another run, is never read in place or copied in: run
   `discover:synthesize` for this run. Step 4 exits 2 on a synthesis or a scan that carries
   another run's id, naming both ids. Validate the contract with
   `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py synthesis --run <run_id>`.
   The scan root is the `scan_root` that `open` or `join` printed: `<path>`, or the commit's
   snapshot for a `--ref` run.

3. Journeys: `resolve` reads `<scan_root>/docs/journeys.md` when it exists, a published
   document read at its fixed path: its last `json` block is the person-confirmed set.
   Otherwise it reads the run's sealed `journeys.json` (the links are then reported as
   candidates, not confirmed journeys). A person-confirmed `docs/journeys.md` wins over the
   run's `journeys.json`, so a trimmed or edited set is never replaced by the candidates.
   When the run has neither, invoke `discover:journeys` by name with `--run <run_id>` and
   `<scan_root>` as its path (for a `--ref` run that is the snapshot, never the live tree). It seals its contract as
   `journeys.json` in the run and replies with the run id, the sealed path and a summary:
   use the sealed file as it is, and never rewrite the contract from the reply.
   Journeys whose `status` is `trimmed` are not analyzed.

4. Resolve:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/exposure.py resolve --run <run_id>

   It builds the graph at `<run_dir>/graphify-out/graph.json` and writes
   `exposure.resolution.json` in the run (the resolution's path is printed). The resolution
   file records `journey_source`, the `journeys[]` and, per dependency, its `sites[]`; it
   names no path and carries the run's id. The file may hold your edits, so a re-run
   refuses to replace it and exits 2; add `--force` only to discard them and start over.
   `--force` deletes the old resolution before the graph is rebuilt, so if the rebuild then
   fails no resolution file remains: copy it aside first if you may want it back. Once
   `exposure.json` exists the resolution is frozen and `--force` is refused: start a new run.

5. LLM resolution, edit `exposure.resolution.json` in place (the path
   `runfiles.py path [path] --run <run_id> exposure.resolution.json` prints; keep its
   `run_id`):
   - A journey with a null `node_id` lists its `candidates` (node id, label,
     location) and a `reason`. Read each candidate with
     `GRAPHIFY_NO_AUTO_REFRESH=1 graphify explain "<node id>" --graph <run_dir>/graphify-out/graph.json`
     (without the variable, graphify may rewrite its skill in the user's home)
     and the cited code. To resolve it, set `node_id` to an id that exists in
     the graph and `resolved_by` to `"llm"`; keep `reason` as is. To leave it
     unresolved, keep `node_id` null and `resolved_by` null; a null `node_id`
     needs a `reason` string.
   - A site with a null `node_id` and reason `file_not_in_graph` may be
     resolved the same way (`node_id`, `resolved_by: "llm"`). Sites left null
     keep their `reason`, which must stay one of `not_code`, `malformed`,
     `file_not_in_graph`. Sites carry no `candidates`. By
     definition a `file_not_in_graph` site usually has no node whose
     `source_file` equals its file, so most such sites stay null: leave them
     null unless a node plainly matches (for example, only the path form
     differs). Do not read all of `graph.json`; search it with `rg` or `jq`
     (each node has `nodes[].id`, `label` and `source_file`) for the site's
     file name, run `GRAPHIFY_NO_AUTO_REFRESH=1 graphify explain "<node id>" --graph
     <run_dir>/graphify-out/graph.json` on any match, and read the cited code
     around the site's line before choosing one.
   - Never guess, and never point an entry at a function that registers many
     handlers; leave it null instead. Change no other field.

6. Link:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/exposure.py link --run <run_id>

   It re-validates the whole resolution file, so a `node_id` outside the graph
   or a bad `resolved_by` exits 2 naming the offender: fix the file and re-run.
   It finds `graphify-out/graph.json` in the run and re-derives the call-only graph
   (`graph.calls.json`) from it in the skill's scratch; when `graph.json` is gone it exits 2
   naming the file and saying to run resolve again in a new run. It also exits 2 when the resolution's `engine.relations` are not the
   relations this tool searches (a resolution from an older version): rerun
   step 4 with `--force`.
   It writes `exposure.json` in the run (path printed) and resets every review to `none`,
   so a re-run refuses to replace an `exposure.json` that holds reviews and exits 2; add
   `--force` only to discard them, then redo steps 8 through 11 (review, enrich, validate,
   report). Once step 9 has
   written `synthesis.exposure.json`, `exposure.json` is frozen: start a new run to change it.

7. Review the `not_reached` links, the ones with a `structural_hint` first
   (the graph found no path, but the code suggests a blind spot such as a
   dynamic import, registry or module-level call), then by
   `business_criticality`. Start from the journey's entry point and read the
   code. Claim the file with `runfiles.py draft [path] --run <run_id> exposure.review.json`,
   write exactly this into the path it prints, and seal it with
   `runfiles.py seal [path] --run <run_id> exposure.review.json`:

       {"reviews": [{"journey_id": "J1", "dependency_id": "service:redis", "review": "uncorroborated", "note": "app/orders.py:9 calls cache.client() on this path"}]}

   Add `"run_id": "<run_id>"` beside `reviews`; the seal refuses a file without it.
   Each row has exactly `journey_id`, `dependency_id`, `review` and `note`.
   `review` is `corroborated` (the code was read and agrees there is no
   route, so the `not_reached` claim stands) or `uncorroborated` (the code
   shows a route, or one is suspected, that the graph missed, so the claim is
   not confirmed). `note` is non-empty and cites
   `file:line`. Review a link at most once per file; links you do not review
   stay `none`.

8. Apply the reviews:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/exposure.py review --run <run_id>

   It reads the sealed `exposure.review.json`. Only a `not_reached` link can be reviewed,
   and a link reviewed more than once in the file is refused (exit 2, naming it). A review
   never changes a status: a reviewed link stays `not_reached`. Applying the same file
   twice gives identical bytes. Once `synthesis.exposure.json` exists the review is
   refused: `exposure.json` is frozen.

9. Enrich:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/exposure.py enrich --run <run_id>

   It writes `synthesis.exposure.json` in the run (path printed), a copy of the
   synthesis in which `health[].conditions[].required_for[]` also carries
   `journey:<id>` for every reachable link. `synthesis.json` is never touched. The copy
   is checked against the `synthesis` schema before it is written. It is what
   `discover:resilience` reads when it is sealed in the run.

10. Validate the contract; it must exit 0. On exit 1, read the printed errors, fix
    the file they name (re-run the step that wrote it, never hand-edit around
    the error), then validate again:

        uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py exposure --run <run_id>

11. Report:

        uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/exposure_report.py --run <run_id> [--title <text>]

    It writes `exposure.html` in the run, naming the run id in the page (path printed), and
    never writes inside the scan root. Then reply with the run id, the three sealed
    paths (`runfiles.py path [path] --run <run_id> exposure.json`, `synthesis.exposure.json`
    and `exposure.html`) and a short summary: the journey source (confirmed or
    candidate), the reachable, `not_reached` and unresolved link counts, the
    unresolved journeys with their reasons, and the corroborated and
    uncorroborated review counts. Never paste the contract itself.

## Rules

- Read-only. The graph is built in the run and nothing is written into the
  target. Nothing is executed, started or queried at runtime.
- `not_reached` is never proof that a journey does not use a dependency: the
  graph is static. A review is a second look and is never rewritten to
  `reachable`; an `uncorroborated` note says the code shows a route the graph missed,
  and the status stays `not_reached`.
- The path search follows `calls`, `indirect_call`, `inherits` and `method:constructor` links only, so
  reaching a class reaches its constructor and not its other methods. That holds only for the constructor labels
  `__init__`, `__new__` and `constructor`; the constructors of other languages (Java and Kotlin, Ruby `initialize`,
  PHP `__construct`, Rust `new`) are unmeasured and not followed, a recall loss in the safe direction. The gate results measured
  for this relation set (recorded in the marketplace repository, not shipped with this plugin) show two kinds of
  truly reachable pair it misses: a call made through dynamic import or dynamic dispatch the graph does not record, and a call at module
  level, which no function node carries. Such a link is `not_reached`, with a structural hint when the raw
  graph connects the two ends.
- Cross-service paths are not followed: a journey that reaches a dependency
  only through another component over the network is `not_reached`.
- No criticality judgment beyond carrying each journey's
  `business_criticality`.
- Invoke `discover:synthesize` and `discover:journeys` by name, never by
  path, and never run another plugin's scripts.
- Record names and locations, never a secret value: cite `file:line` and never
  copy argument text, command text or a value into a note.

---
name: exposure
description: Find which user journeys reach which run-time dependencies, by resolving each journey entry point and each dependency call site to a node in a code graph and querying the paths between them. A link is reachable, not_reached or unresolved; not_reached is never proof. Read-only. Use when a dependency model needs to say which workflows a failing dependency would break. Emits the discover:exposure contract, a synthesis copy carrying journey ids, and an HTML report.
argument-hint: "[path] [--ref <branch>] [--run <id>] [--out <file.html>]"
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
run dir and nothing is written into the target; the only files written are the
run-dir files listed below (`graphify-out/graph.json`, `graph.calls.json`,
`exposure.resolution.json`, `exposure.json`, `exposure.review.json`,
`synthesis.exposure.json`), the contracts saved in the run dir in steps 2 and 3
(`synthesis.json`, `journeys.json` and whatever
`discover:journeys` saves beside it), the HTML report, and the `cache/last_query_stamp`
files that `graphify path` and `graphify explain` write beside whichever graph
file they are given (`<run_dir>/graphify-out/cache/` and a temporary directory).
Overlapping runs in one run dir are not supported: the run dir is keyed by
repository, so run one exposure session per repository at a time.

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

    /discover:exposure [path] [--ref <branch>] [--run <id>] [--out <file.html>]

`--out` overrides the report location in step 11.

## Procedure

1. Preflight: run `graphify --version`. When it is absent or older than the
   `min_version` in `${CLAUDE_PLUGIN_ROOT}/requirements.json`, stop and print
   the install command declared there.

2. Obtain the `synthesis` contract. Handed `--run <id>`, run
   `runfiles.py join [path] --run <id>` and use the `directory` and `scan_root` it prints;
   otherwise run `runfiles.py open [path] [--ref <ref>] --skill discover:exposure` and then
   `depscan.py --run <run_id>`; the tree to read is its `scan_root`. `<run_dir>` is that
   `directory`, where the six discovery envelopes and the `synthesis` contract are saved.
   Neither writes into the repo:

       python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py join [<path>] --run <run_id>
       python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py open [<path>] [--ref <ref>] --skill discover:exposure
       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py --run <run_id>

   (`join` when handed `--run`, `open` otherwise; skip `depscan.py` when
   `runfiles.py path [path] --run <run_id> depscan.json` already prints a scan.)
   Handed no contract and finding none in the run, invoke `discover:synthesize` by name
   with `--run <run_id>` and the target. It seals its contract as `synthesis.json` in the run
   and replies with the run id, that path and a summary: use the sealed file as it is, and
   never rewrite the contract from the reply. `<synthesis>` below is the path
   `runfiles.py path [path] --run <run_id> synthesis.json` prints.
   Handed a contract instead, `<synthesis>` is that file (unless it is already the run's),
   or, for a contract handed as text, write it with the file-writing tool as exact JSON
   into the directory `runfiles.py scratch [path] --run <run_id> --skill discover:exposure`
   prints. Step 4 exits 2 when the run's scan
   (`depscan.<run_id>.json`) is missing or its
   `ref` is not the contract's (both the working tree, or the same commit), so a
   contract handed for another ref is refused: re-run `discover:synthesize` on
   the current ref.
   Either way, validate it with `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py synthesis <synthesis>`.
   The scan root is the `scan_root` that `open` or `join` printed: `<path>`, or the commit's snapshot for a `--ref` run.

3. Journeys: when `<scan_root>/docs/journeys.md` exists the script reads its
   last `json` block (the confirmed set) and ignores any journeys file.
   Otherwise invoke `discover:journeys` by name with `--run <run_id>` and
   `<scan_root>` as its path (for a `--ref` run that is the snapshot, never the
   live tree). It saves its contract as `journeys.json` in the run and replies
   with the run id, the sealed path and a summary: pass the saved file to step 4 as it is
   (the path `runfiles.py path [path] --run <run_id> journeys.json` prints), and
   never rewrite the contract from the reply. The links are then reported as
   candidates, not confirmed journeys.
   Journeys whose `status` is `trimmed` are not analyzed.

4. Resolve:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/exposure.py resolve --root <scan_root> --synthesis <synthesis> --run-dir <run_dir> [--journeys <journeys_path>]

   Pass `--journeys` only when `discover:journeys` sealed a contract; `<journeys_path>` is the
   path `runfiles.py path [path] --run <run_id> journeys.json` prints.
   It builds the graph into `<run_dir>/graphify-out` and writes
   `<run_dir>/exposure.resolution.json` (its path is printed). That file
   records the scan `root`, the `graph` path (`<run_dir>/graphify-out/graph.json`),
   `journey_source`, the `journeys[]` and, per dependency, its `sites[]`. The file may
   hold your edits, so a re-run refuses to replace it and exits 2; add
   `--force` only to discard them and start over. `--force` deletes the old
   resolution before the graph is rebuilt, so if the rebuild then fails no
   resolution file remains: copy it aside first if you may want it back.

5. LLM resolution, edit `exposure.resolution.json` in place:
   - A journey with a null `node_id` lists its `candidates` (node id, label,
     location) and a `reason`. Read each candidate with
     `graphify explain "<node id>" --graph <run_dir>/graphify-out/graph.json`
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
     file name, run `graphify explain "<node id>" --graph
     <run_dir>/graphify-out/graph.json` on any match, and read the cited code
     around the site's line before choosing one.
   - Never guess, and never point an entry at a function that registers many
     handlers; leave it null instead. Change no other field.

6. Link:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/exposure.py link <run_dir>/exposure.resolution.json

   It re-validates the whole resolution file, so a `node_id` outside the graph
   or a bad `resolved_by` exits 2 naming the offender: fix the file and re-run.
   It also exits 2 when the resolution's `engine.relations` are not the
   relations this tool searches (a resolution from an older version): rerun
   step 4 with `--force`.
   It writes `<run_dir>/exposure.json` (path printed) and replaces
   `exposure.json` and resets every review to `none` on each run, so after any
   re-run redo steps 8 through 11 (review, enrich, validate, report).

7. Review the `not_reached` links, the ones with a `structural_hint` first
   (the graph found no path, but the code suggests a blind spot such as a
   dynamic import, registry or module-level call), then by
   `business_criticality`. Start from the journey's entry point and read the
   code. Write `<run_dir>/exposure.review.json` as exactly:

       {"reviews": [{"journey_id": "J1", "dependency_id": "service:redis", "review": "uncorroborated", "note": "app/orders.py:9 calls cache.client() on this path"}]}

   Each row has exactly `journey_id`, `dependency_id`, `review` and `note`.
   `review` is `corroborated` (the code was read and agrees there is no
   route, so the `not_reached` claim stands) or `uncorroborated` (the code
   shows a route, or one is suspected, that the graph missed, so the claim is
   not confirmed). `note` is non-empty and cites
   `file:line`. Review a link at most once per file; links you do not review
   stay `none`.

8. Apply the reviews:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/exposure.py review <run_dir>/exposure.json <run_dir>/exposure.review.json

   Only a `not_reached` link can be reviewed, and a link reviewed more than
   once in the file is refused (exit 2, naming it). A review never changes a
   status: a reviewed link stays `not_reached`. Applying the same file
   twice gives identical bytes.

9. Enrich:

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/exposure.py enrich <run_dir>/exposure.json <synthesis>

   It writes `<run_dir>/synthesis.exposure.json` (path printed), a copy of the
   synthesis in which `health[].conditions[].required_for[]` also carries
   `journey:<id>` for every reachable link. `synthesis.json` is never touched.
   This copy is what `discover:resilience --exposure` reads.

10. Validate both, each must exit 0. On exit 1, read the printed errors, fix
    the file they name (re-run the step that wrote it, never hand-edit around
    the error), then validate again:

        uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py exposure <run_dir>/exposure.json
        uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py synthesis <run_dir>/synthesis.exposure.json

11. Report:

        uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/exposure_report.py <run_dir>/exposure.json [--out <file.html>]

    The default is `<run_dir>/exposure.html`; the report is never written
    inside the scan root. Then emit the `exposure` contract (the contents of
    `exposure.json`) and a short summary: the journey source (confirmed or
    candidate), the reachable, `not_reached` and unresolved link counts, the
    unresolved journeys with their reasons, the corroborated and
    uncorroborated review counts, and the three paths
    (`exposure.json`, `synthesis.exposure.json`, `exposure.html`).

## Rules

- Read-only. The graph is built in the run dir and nothing is written into the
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

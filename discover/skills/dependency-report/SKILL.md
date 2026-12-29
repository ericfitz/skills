---
name: dependency-report
description: Render the dependency-model synthesis contract into a human-readable document — an inventory summary by category, the health definitions, the Mermaid dependency graph, cycles, and assumptions; with --html, also an offline HTML page in the run that adds the protection found in the code. Read-only. Use when a system's dependency and health picture needs to be handed to a reader rather than a downstream contract consumer. Seals dependencies.md in the run and publishes it to docs/dependencies.md for a working-tree run; a --ref run leaves the checked-out tree untouched.
argument-hint: "[path] [--ref <branch>] [--run <id>] [--html]"
---

# dependency-report

Render the `synthesis` contract into `dependencies.md` in the run, published to
`docs/dependencies.md` (see step 4; a `--ref` run is not published): a human-readable
document covering the inventory, the health definitions, the dependency
graph, its cycles, and the assumptions behind all of it.

With `--html` it also writes `dependencies.html` in the run (step 5).

**This skill writes its report and executes nothing against the target.** It reads the
`synthesis` contract (and, for `--html`, the `resilience` contract); nothing is built,
started, resolved, or queried at runtime. In the repository it writes `docs/dependencies.md`
(step 4); storing a contract produced on the way writes only the run database. The copies
of stored contracts in the run directory are read-only.

Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/synthesis.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/synthesis.example.json`
Validate the run's contract with `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py synthesis --run <run_id>` (exit 0 = valid; with no draft, the stored contract is checked and left unchanged).
Definitions: `${CLAUDE_PLUGIN_ROOT}/references/definitions.md`
Mermaid renderer: `${CLAUDE_PLUGIN_ROOT}/scripts/depgraphlib/mermaid.py`

## Usage

    /discover:dependency-report [path] [--ref <branch>] [--run <id>] [--html]

`--html` adds an offline HTML page after the Markdown (step 5). Without it, step 5 is
skipped and nothing else changes. The first HTML report of a run takes longer, because
the resilience analysis runs first.

In this file `runfiles.py` is short for `${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py`, where
`${CLAUDE_PLUGIN_ROOT}` is this plugin's install root (if it is not substituted, resolve it
from the directory holding this SKILL.md, two levels up).

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run
`runfiles.py open [path] [--ref <branch>] --skill discover:dependency-report` and use the
same. `<run_dir>` below is that `directory`; the ref belongs to `open`, and a joined run
keeps the ref it was opened with.

There is no output flag: the reports are run files, and the only copy made is the
Markdown one that `publish` names.

Bootstrap: if the run has no sealed `synthesis.json` (`runfiles.py path [path] --run <run_id>
synthesis.json` prints its path when it has), invoke `synthesize` by name with `--run <run_id>` and the target, and read the
`synthesis.json` it seals (it replies with the run id and the path, not the contract text). `synthesize` in turn invokes
`discover:topology` and the six discovery skills by name to build one — never
invoke any of them yourself, and never run the inventory script by
path.

## Procedure

1. Obtain the contract. Take the sealed `synthesis.json` of the run (the path
   `runfiles.py path [path] --run <run_id> synthesis.json` prints), or invoke `synthesize` by name with `--run <run_id>` and read the
   `synthesis.json` whose path it reports. Its `package_graph`, when present, is large
   and this report does not render it: do not read it into context. Read the rest with
   `jq 'del(.package_graph)' <path>` (without `jq`, a short python3 script that drops the same key), and query the section itself only with a script or `jq`.
   The rest can still be hundreds of KB, most of it the package inventory: select the fields
   each section below renders, one section at a time, rather than printing it whole.

2. Assemble the sections of the document, in order — the document
   itself is written after step 4's verification, not here:
   - **Provenance**, one line opening with `Run <run_id>`, then the contract's `target`, and its `ref` name
     and commit when present, or "working tree" when absent — so a reader
     can tell which branch the document describes. When the contract has
     `scanned_image`, the line also gives its `ref` and `digest`, as code spans. Add the scan confidence of
     every category whose `inventory.provenance.<cat>.confidence` is not
     `high` — `partial`, `low`, or not recorded.
   - **Components**: the system's own parts from `components[]` — id, name,
     role, evidence — or, when the list is absent or empty, that no
     topology was supplied so no component appears in the graph or health.
     They are what the inventory is depended on by, not part of it.
   - **Inventory summary**, one subsection per category present in
     `inventory.categories`. For a category whose `status` is `discovered`,
     list its dependencies — name, lifecycle, evidence — or state plainly
     that the list is empty. A category whose confidence is not `high` opens
     with the confidence and with the statement that the list may be
     incomplete; an empty list from such a scan is "none found", never
     "none". `package` is the exception: in place of the incomplete-list
     sentence, say that a scan confidence that is not `high` qualifies only
     its loading sites; the inventory itself is syft's and is not called
     incomplete on that account. Still state the confidence value, and say that
     for `package` it is a proxy inherited from the shared scan: a language the
     scan skipped for env and resilience analysis (a Java-only tree, say) makes
     it `partial` even where that language's loading sites were scanned, so
     `partial` there is conservative, not a sign of missed sites. Under each
     `package` dependency that has `details.loading_sites`, list every site's
     `kind` and `file:line`; a dependency with none lists nothing, and an empty
     list never reads as "confirmed bundled". Assumptions about computed or
     unmatched loading sites go in the category's assumptions. The `package`
     category is rendered as three subsections, split by `details.ecosystem`:
     "OS packages" (`apk`, `deb`, `rpm`), "Build and deploy tools"
     (`github-actions`, `terraform`) and "App libraries" (everything else). The
     confidence sentences above stay with the category, and are said once. For a
     category whose `status` is `not-applicable`, say the category does not
     apply to this project. For a category whose `status` is `failed`, state
     that the scan for that category failed and why, if the contract's
     assumptions say why — never
     describe a failed category's empty list as "no dependencies"; a failed
     scan and an empty result are different findings, and this document is
     the last place a reader can still tell them apart. For any of the six
     categories absent from `inventory.categories` entirely — no skill ran
     for it — name it and state plainly that no discovery ran, never that it
     has none: an absent category is a third state, distinct from both an
     empty discovered list and a failed scan.
   - **Health definitions**: reproduce the taxonomy from `definitions.md`
     (healthy, unhealthy, degraded — stated as prose intent, not yet
     technically defined), then list each `health[]` entry's `service_id`
     — a `service:` id (what the service needs) or a `component:` id (what
     the component needs to be reachable and to run; the field name is
     historical) — and its `conditions[]`: `kind`, `subject_id`, `expectation` (or, when
     `expectation` is `null`, state plainly that no declaration was found —
     never that a bound is confirmed absent), `required_for`, and
     `evidence`. When any category's confidence is not `high`, state that
     the conditions come from an inventory with those categories and that a
     missing condition is not evidence that none exists.
   - **Dependency graph**: see step 3. Component nodes render in the
     `[[subroutine]]` shape; say so in a one-line legend.
   - **Cycles**: list each cycle detected in `graph.cycles`, or state there
     are none. `graph.cycles` is not an exhaustive enumeration of every
     simple cycle in the graph — say so, rather than presenting the list as
     complete.
   - **Assumptions**: list every entry from both the top-level
     `assumptions[]` and each `inventory.categories.<cat>.assumptions[]` —
     `claim` and `why_unconfirmed`, category entries labelled with their
     category. Most assumptions live in the categories; do not stop at the
     top-level list.

3. Render the Mermaid graph from the contract's own `graph.nodes` and
   `graph.edges` — they already carry everything the diagram needs. Do not
   re-scan the target or re-invoke any discovery skill to produce it. Reuse
   `to_mermaid`, the same renderer `depgraph.py` calls, applied to `graph`
   from the contract:

       PYTHONPATH=${CLAUDE_PLUGIN_ROOT}/scripts python3 -P -c "
       import json
       from depgraphlib.mermaid import to_mermaid
       contract = json.load(open('CONTRACT.json'))  # substitute the path `runfiles.py path` printed for synthesis.json
       print(json.dumps(to_mermaid(contract['graph'])))
       "

   Keep `-P`: without it, a module of the working directory would be imported in place of the real one.
   This returns `{"mermaid": ..., "degraded": ..., "node_count": ...,
   "reason": ..., "view": ..., "collapsed": ...}`. When `degraded` is
   `false`, embed `mermaid` in a ` ```mermaid ` fence. When `view` is
   `"collapsed"` the graph was over the node cap, so the fence shows every
   component and service plus one rolled-up node per other category: state
   above the fence that it is a collapsed view, which categories were rolled
   up and how many nodes each holds (from `collapsed`), and that the full
   graph is in the contract. **When `degraded` is `true`, do not emit a fence at
   all** — a truncated or absent diagram rendered as if complete would read
   as "this is the whole graph." Instead, state in prose, in the graph
   section, that the graph exceeded the node cap, the `node_count`, and the
   `reason` given.

4. Keep the working files in the run's scratch directory for this skill,
   `runfiles.py scratch [path] --run <run_id> --skill discover:dependency-report`, which
   prints it: the fence's source goes in `fence.mmd` there. If `mmdc` can be run,
   verify the fence renders before writing the document:

       (cd "$(mktemp -d)" && npx -y --registry=https://registry.npmjs.org/ -p @mermaid-js/mermaid-cli@12.2.0 mmdc -i <scratch>/fence.mmd -o <scratch>/graph.svg)

   Run it from that empty directory, with absolute paths: in the target, npm would take the
   registry from its `.npmrc` and the program from its `node_modules`. If `mmdc`
   cannot be run (no network, `npx` unavailable), say so plainly in the graph section: the
   diagram was not render-verified. Only now, with every section assembled and the graph
   verified (or its unverified status noted), write the document. Its header carries the
   run id: the title, then the provenance line, which opens with `Run <run_id>`.
   - Claim the draft with `runfiles.py draft [path] --run <run_id> dependencies.md`,
     write the document to the path it prints, and seal it with `runfiles.py seal [path]
     --run <run_id> dependencies.md`.
   - Then publish it: `runfiles.py publish [path] --run <run_id> dependencies.md` copies
     it to `docs/dependencies.md` in the target and prints that path. It writes nothing
     and prints a note on standard error instead of the path when the run is a `--ref` run
     (the checked-out branch is not the one the document describes, and another agent may be
     working in that tree), or when the file already there differs from this one only in its
     run id.

5. Only with `--html`, and after step 4 has published the Markdown (or said why not):
   - Obtain `resilience.json`: the run's sealed one (the path `runfiles.py path [path]
     --run <run_id> resilience.json` prints), or, when the run has none, invoke
     `discover:resilience` by name with `--run <run_id>` and the target.
   - Run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/dependency_report.py --run
     <run_id>` (Python 3.11 or later). It reads and validates the run's sealed `synthesis.json` and
     `resilience.json`, writes `dependencies.html` in the run (a second run replaces
     it) and prints `Report saved: <path>`. On failure it prints one `{"error": ...}`
     object on standard error, exits 2 and leaves any earlier page untouched.
   - The page stays in the run: it is not copied to `docs/` or published.
   - If `discover:resilience` or the command fails, the Markdown still stands. Report
     the failure plainly, with its reason, and do not write the page by hand.

6. Publish the Markdown document as an Artifact only when asked to; do not publish
   one by default.

7. Emit a short prose summary: the run id, the sealed path of the document and the published path (or that a `--ref` run is not published),
   category count by status, the categories whose scan confidence is not
   `high`, component count, health entry
   count, cycle count, and whether the graph was render-verified. With `--html`, add the
   path of `dependencies.html`, or why there is none.

## Rules

- Read-only. Nothing is built, started, resolved, or queried at runtime;
  this skill writes its report and reads the contracts it renders.
- `null` in `expectation` means no declaration was found — never that a
  bound is confirmed absent.
- An empty `dependencies` list with `status: "discovered"` is a legitimate finding.
  A category whose `status` is `failed` is a different finding and must be
  stated as failed, never rendered as if it were an empty discovered list.
- A missing `inventory.provenance`, a missing entry, or a `null` confidence is
  not recorded, and is never read as `high`. Never present a low-confidence
  result as settled.
- The report is a rendering. It adds no facts the contracts do not carry —
  no criticality, ranking, or blast radius judgment. The Markdown renders
  `synthesis` only and states no health state beyond what `health[]` already
  states; the HTML page also shows the statuses in `resilience.json`.
- Never run the inventory script by path; obtain the contract from
  `synthesize` by name. Obtain `resilience.json` from `discover:resilience`
  by name.

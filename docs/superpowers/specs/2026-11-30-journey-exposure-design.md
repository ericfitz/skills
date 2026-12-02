# discover — journey exposure: which journeys reach which dependencies

Design spec for [#54](https://github.com/ericfitz/skills/issues/54), split from
[#49](https://github.com/ericfitz/skills/issues/49); part of
[#46](https://github.com/ericfitz/skills/issues/46).

Date: 2026-11-30

Decisions labeled **(Eric)** were made by the user in the brainstorm. Everything else
is the author's call and is open to correction.

## Problem

`discover:synthesize` reserves `required_for[]` on every health condition for this
work. Until it lands, that field carries only static evidence (a component name, an
entry point, a consuming file), so nothing says which customer journeys break when a
dependency fails. Two downstream consumers need that answer:

- an agent that improves integration-test coverage (#54's primary consumer) **(Eric)**;
- the chaos test plan (#51), which ranks fault scenarios by journey criticality.

## Goals

- For each journey, determine which dependencies its code path reaches, with the path
  as evidence.
- Emit this as a versioned contract with a human-readable HTML report **(Eric)**.
- Populate `required_for[]` on synthesis health conditions with journey ids.
- Run standalone on any repository, and be more trustworthy when journeys have been
  human-confirmed **(Eric)**.

## Non-goals and anti-goals

- Does not decide which journeys exist or confirm them (`discover:journeys` and
  `test-integration` own that).
- Does not discover external facts (DNS, ports, IAM). That is layer 1's job; the
  reachability engine is used for code paths only.
- Does not compute which links existing tests cover **(Eric)**; it reserves
  `covered_by[]` for a later producer.
- Anti-goal: treating "no path found" as proof a journey does not reach a dependency.
  A false negative here would make #51 skip a failure scenario.
- Does not execute or modify anything. Read-only, like every discovery skill.

## Inputs

| Input | Source | Used for |
|---|---|---|
| Journeys | confirmed set in `docs/journeys.md` when present, else `discover:journeys` `candidates[]` | journey ids, `entry_point`, `business_criticality` |
| Dependency sites | `discover:package` `details.loading_sites[]` (`file:line`), `discover:service` client construction sites | the far end of each path query |
| Health and graph | `discover:synthesize` output | the dependency ids and the `health[]` conditions to enrich |
| Code graph | `graphify-out/graph.json`, built by the skill if absent | the reachability engine |

**Journey source (Eric):** either source is accepted. The confirmed set is preferred
when it exists; the contract records `journey_source: confirmed | candidate`.

## Approaches considered

**A. Pure graphify.** Map entry points and dependency sites to graph nodes and run
`graphify path` for every pair. Deterministic and evidence-cited, but a missing path is
ambiguous (graph blind spots: dynamic dispatch, DI wiring, framework routing), and
name-to-node resolution fails silently.

**B. LLM tracing.** An agent follows calls by hand from each entry point. Handles
dynamic wiring, but is not reproducible, is costly on large repos, and offers no
mechanically checkable evidence.

**C. Graphify engine with LLM judgment only at the edges. Chosen (Eric).** A script
runs the path queries. The LLM resolves ambiguous names to graph nodes and reviews
unreached pairs. Results are three-valued so a negative is never read as proof.

## Design

**Placement (author's call).** New skill `discover:exposure` in the `discover` plugin,
a script under `discover/scripts/`, a contract `exposure.schema.json` with a worked
example, and a report renderer in the style of `discover:dependency-report`.

**Link status.** Each journey-to-dependency link carries one status:

- `reachable`: `graphify path` connected the entry point to a site of the dependency
  (amended: on a call-relations-only copy of the graph, see Amendment a). Evidence is
  the node path and the `file:line` of the dependency site.
- `not_reached`: both ends resolved to graph nodes and no path exists. Lower
  confidence; unless the LLM review corroborates it, it is also recorded in
  `assumptions[]`.
- `unresolved`: an end could not be mapped to a graph node. Lists which end and why.

**Contract fields (outline; the plan fixes the schema).** `contract_version`,
`journey_source`, `journeys[]` (id, name, `business_criticality`, entry point,
resolved node), `links[]` (journey id, dependency id, status, path evidence,
`covered_by[]` always an empty array in this version), `assumptions[]`, and resolution
statistics (resolved, reached, unresolved counts).

**`required_for[]` population (author's call).** The exposure contract is the primary
product. A script then writes journey ids (`journey:<id>`) into `health[].required_for`
of a copy of the synthesis output, adding only `reachable` links. Discovery and
synthesis outputs are never mutated in place. The synthesis schema description of
`required_for` currently says "components or functions"; it must be amended to admit
journey ids. (Correction: the synthesis example does not already show journey ids;
it is left unchanged. The conditions that receive them are fixed by Amendment d.)

**Feasibility check (Eric).** Folded into the design, not a standalone spike: the first
plan task runs path resolution on this repository and one fixture repository and
reports the resolved, reached and unresolved rates. This task also settles what `sem`
adds (unverified at design time). If the rates are poor, work returns to this design
before anything else is built.

**Report.** An HTML renderer shows each journey with its exposed dependencies, the
status of each link, expandable path evidence, and a banner stating the journey source
so a reader can see how much to trust it.

## Builder-check resolutions (author's calls)

- **Id space.** Links are per dependency, not per site. Dependency ids are the shared
  `<category>:<slug>` ids that `depgraph.py` and `idmap.py` already derive, and they
  equal the synthesis graph node ids and `health[].subject_id`. A link is `reachable`
  when any site of the dependency is reachable; every site tried is kept as evidence.
- **Entry points.** `entry_point` is a free string (route, CLI command, UI element).
  The builder resolves it to a graph node with heuristics, then LLM judgment for the
  remainder. A journey whose entry point cannot be resolved ships with all its links
  `unresolved`, and #51 treats every dependency as possibly exposed to it.
- **Confirmed set format.** `docs/journeys.md` ends with a fenced json block holding the
  confirmed set in the `discover:journeys` contract shape (written by the
  `test-integration` skill), so ids match `candidates[]` ids. Reading that well-known
  path is the intended interface, not a reach into the plugin directory.
- **Gate outcome.** The plan stops after the feasibility task. Every later task is
  conditional on its result; a failed gate reopens this design.
- **Tools.** `graphify` is a required tool in `discover/requirements.json`; `sem` is
  decided by the feasibility task. (Amended, see Amendment b: the graph is built fresh in
  the run dir, never by `graphify update .` in the target, so a stale graph is never used.)
- **LLM step.** A bundled script does the path queries and writes an intermediate
  resolution file; SKILL.md steps run the LLM resolution and review between script
  stages. Each link carries `review: none | corroborated | uncorroborated`; an
  `uncorroborated` `not_reached` also goes in `assumptions[]`.
- **Enriched output.** `required_for[]` population writes a new file beside the
  synthesis output (`synthesis.exposure.json`), leaving the original untouched. Only
  the schema description is amended; no version changes (project rule).
- **Service boundaries.** A path that crosses to another component over the network
  is not followed by graphify; such links stay `not_reached` and the limitation is
  stated in `assumptions[]`. The contract does not claim cross-service exposure.
- **Rendering.** The renderer reuses `reportlib`; `--ref` runs write under the run
  directory like the other discover skills.

## Constraints

- Read-only; factual claims carry `file:line`; inferred but unconfirmed claims go in
  `assumptions[]`.
- Skills record no secret values.
- The skill consumes other plugins' output by invoking the producing skill or reading
  the published contract, never by reaching into another plugin's directory.
- Derived artifacts follow CLAUDE.md: `verify-marketplace.sh` skills list, Codex
  manifests regenerated, README section, `docs/ARCHITECTURE.md` node and catalog row.
- No version bumps without the user declaring the feature productionized.

## Left to the builder

Name-to-node resolution heuristics per language; the graphify build and refresh
command; the report layout; the exact schema; test fixtures; thresholds the
feasibility gate uses to call the rates poor.

## Downstream

#50 and #51 read `required_for[]` and the exposure contract. #51 prioritizes scenarios
using `business_criticality`, and must treat `unresolved` and `not_reached` links as
possibly exposed.

## Amendments (controller-accepted during implementation; approved by Eric 2026-12-01)

These deviate from the text above. They were accepted by the controller under autonomous
mode while implementing issue #54; they are architectural and are not yet approved by Eric.
Each is a deviation from the earlier text it names.

a. **`reachable` means a path in a call-only copy of the graph.** Deviates from "`graphify
   path` connected". Plain `graphify path` also joins same-file symbols through `contains`
   links, which made unrelated pairs `reachable`. `link` runs `graphify path` with `--graph`
   on `<run_dir>/graph.calls.json`, which keeps only links whose relation is in
   `CALL_RELATIONS` (`exposurelib/codegraph.py`). When that finds nothing, the raw graph is
   queried and a hit is kept on the `not_reached` link as `structural_hint`; a raw-graph hit
   never makes a link `reachable`.
b. **The graph is built in the run dir, never in the target.** Deviates from "always runs
   `graphify update .`". The build runs `graphify update <root>` with `GRAPHIFY_OUT` set to
   `<run_dir>/graphify-out`, so nothing is written into the scan root and every run builds a
   fresh graph.
c. **Dependency sites and universe.** Sites come from a run service's `evidence[]` and
   `details.used_by[].evidence[]`, and from a package's `details.loading_sites[].evidence[]`
   (`exposurelib/sites.py`). The analyzed universe is the run-lifecycle services plus the
   packages that have a loading site. A dependency outside it gets no link, and absence of a
   link is not evidence of non-exposure (the contract, SKILL.md and report banner say so).
d. **`required_for` rule.** For a `reachable` link (journey J, dependency D), `journey:<J>`
   is appended to every condition under the health entry whose `service_id` is D, and to
   every condition anywhere whose `subject_id` is D (`exposurelib/enrich.py`). Only
   `reachable` links contribute.
e. **The resolution file records the scan root.** `exposure.resolution.json` carries a
   required absolute `root` (`exposure.py` writes it; `validate_resolution` rejects a missing
   or non-absolute one), used by `link` to refuse an output path inside the scan root.
   `RESOLUTION_VERSION` stays 1.
f. **`required_for` description wording.** The synthesis schema's `required_for` description
   says "static call-graph analysis found a path" instead of "reachable", because the layer-1
   schema tests ban the word "reachable" in the synthesis contract.
g. **The relation set is chosen by measurement (Eric's decision, 2026-12-01, issue #134).** The relations the path
   search follows are the candidate that passes every threshold on three gates (the base fixture, the wide fixture
   and this repository), selected by the rule fixed before measurement: fewest false `reachable` pairs, then most
   truly reachable pairs reached, then fewest tokens. The set chosen is `calls`, `indirect_call`, `inherits` and
   `method:constructor` (a `method` link followed only into a constructor), with 0/13, 0/33 and 0/98 false
   `reachable` pairs and overall recall 5/7, 7/7 and 9/12; the earlier set over-reached on the wide fixture
   (8/33 false). "`CALL_RELATIONS`" in Amendment a now means this set. Numbers and results:
   `docs/superpowers/decisions/2026-12-01-journey-exposure-feasibility.md`, Addendum.

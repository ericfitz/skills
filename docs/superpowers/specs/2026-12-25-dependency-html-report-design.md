# Dependency HTML report: design record (issue #196)

Status: brainstorm record, 2026-12-25. Eric approved the direction shown in the prototype
("I love it. I don't have any further feedback."). This is not yet a full spec: the open
questions at the end must be settled, and the sections a spec needs (generator, contract
changes, tests, publishing) are not written.

Prototype: `2026-12-25-dependency-html-report-prototype.html` in this directory. It uses
fictional data (a made-up system called parcel-shop, 427 items) generated in the page's own
script. It loads Cytoscape.js, dagre and cytoscape-dagre from CDNs, so it needs a network
connection; the real report must not (see "Constraints").

## Goal

A single-page HTML report of everything a system needs in order to operate: libraries,
external services, settings, secrets and permissions, network connections, and compute and
platform. There are too many items to show at once, so the page opens with a summary and lets
the reader drill down. Every label and explanation must make sense to a reasonably technical
reader who does not know how the discover skills work.

## Decisions Eric made

These are human-made decisions from the 2026-12-25 session.

1. **No superpowers workflow for this design.** Eric asked for the design to be worked out
   directly, with a prototype.
2. **The whole graph is the centerpiece** of the Explore section (he chose this over a
   per-item one-hop diagram and over offering both). It is full width and leads the section.
3. **Cytoscape.js with the dagre layout**, read left to right: parts of the system, then what
   they need, then what those need.
4. **A summary of the system under the title**: one or two paragraphs saying what the reviewed
   system is, before the counts paragraph.
5. **Wording of the counts paragraph**: "427 conditions must be satisfied for parcel-shop to
   work", not "427 things must be in place".
6. **Every external service has one leaf node, "Transitive dependencies"**, shown when the
   service is expanded. It marks that the service has dependencies of its own that the report
   cannot see. It is not clickable or expandable and carries no metadata for now; more may be
   added there later.
7. **No to-scale bars.** The count of dependencies is not an interesting scale; impact is, and
   it is not measured. The bars were removed, and the count-based shading in the
   "Who needs what" table was flattened for the same reason.
8. **Filter and pivot on the impact-related facts**: can fail while running, how many parts
   rely on it, when it is needed, and what protection was found.
9. **Pre-built lifecycle filters**: Build, Startup, Runtime.
10. **A graphical indication of the protection found for each dependency**, color and shape
    coded by how complete it is, rolling up so that each level shows the weakest status of
    everything beneath it.

## Page structure (as prototyped)

1. **Title band**: "What <system> needs in order to run", the system summary, the counts
   paragraph, and a provenance line (branch, commit, date, and that nothing was executed).
2. **Six types of requirement**: one card per type with its count, a one-line explanation, a
   breakdown by kind, how many can fail while running, and how complete the scan was.
3. **Who needs what**: a table of system parts against types. Each number opens the matching
   items.
4. **Explore everything**:
   - Filters above the graph: group by, lifecycle, type, used by, relied on by, protection,
     can fail while running. They apply to the graph and the list.
   - The graph starts with the parts and one closed box per group, with counts on the arrows.
     Clicking a box opens it. Libraries open to the direct ones; "+N" after a library means it
     brings in N more (double-click to show them). "+?" after an external service reveals its
     "Transitive dependencies" leaf.
   - Clicking a node or arrow opens an inspector that slides in on the right; the graph
     shrinks beside it. For an item it shows: what it is in one sentence, the shortest route
     from the system's code to it (also highlighted in the graph), what needs it, what it
     needs, other facts about the same thing, details, protection found, conditions that must
     keep holding, where it was found, and the raw record.
   - A grouped list below the graph is the keyboard route to every item. Choosing an item
     there reveals it in the graph.
5. **Protection found in the code**: a table opened level by level (part, type, item). Each
   row shows the weakest result beneath it for each of the five kinds of protection.
6. **What can fail while the app is running**: the health conditions per part, with a note
   that they are read from source, not observed.
7. **Gaps and open questions**: scan completeness per type, unconfirmed assumptions, and
   things not found (services with no time limit, limits with no declared value, circular
   references between libraries).

## Plain-language terms

| Contract term | On the page |
|---|---|
| package | Libraries |
| service | External services |
| config | Settings |
| security | Secrets and permissions |
| network | Network connections |
| platform | Compute and platform |
| component | Part of the system |
| lifecycle build / run | Needed only to build and test / Needed while running |
| health condition | Can fail while running |
| null expectation | No limit found in source |
| assumption | Assumed but not confirmed |
| scan confidence high / partial / low | Scan complete / partly complete / incomplete |
| depends_on edge | "needs" |
| relates_to edge | "two facts about the same thing" |

## Protection indicators

Five kinds, in a fixed order: time limits and retries, error handling, logging and metrics,
health check, alarms.

Four statuses, each with its own shape so the status does not rely on color:

| Status | Glyph |
|---|---|
| Found | filled green circle |
| Partly found | half-filled yellow circle |
| Not found | empty red ring |
| Does not apply | gray dash |

Where they appear:

- List rows and the Protection table: a strip of five glyphs.
- Inspector: one row per kind with the status, a sentence, and the evidence.
- Graph: an item that can fail while running is drawn as a larger five-slice wheel, one slice
  per kind. Parts and closed boxes take an outline in the color of the weakest status inside.

Known weaknesses, raised with Eric and not yet resolved:

- A weakest-of rollup saturates: in the sample every part and most boxes come out red. The
  inspector also shows counts per kind ("5 not found, 1 partly, 1 found"), which may be the
  more useful rollup.
- The graph wheels are color-only, because canvas slices cannot be half-filled.
- "Not found" means the scan did not see it in the repository. Alarms and dashboards usually
  live elsewhere. The page says so, but red may still read as an accusation.

## Where the data comes from

- `synthesis.json` (discover) carries the inventory, components, graph, health conditions,
  assumptions, scan confidence, and `package_graph`.
- Each inventory entry's `resilience` block carries timeout, retry, fallback, health check and
  `on_path` (the example uses `startup`, `request`, `build`), which is the source for the
  lifecycle filters.
- The resilience contract (`discover/references/contracts/resilience.schema.json`) already has
  mechanism kinds `timeout`, `deadline`, `retry`, `circuit-breaker`, `fallback`, `metric`,
  `log`, `alarm`, `health_check`, `validation`, `other`, and coverage statuses `covered`,
  `partial`, `gap`, `not_assessable`. The report would read this contract as well as
  synthesis. How those map onto the five kinds and four statuses is not decided.
- No field was found for "uncaught error". It probably needs discovery work.
- The contract has no description of the system; only the target path and each component's
  name and role.

## Constraints carried over from the issue

- One HTML file that opens over `file://` with no HTTP requests: the graph libraries and their
  licenses are embedded, and the page uses system fonts only.
- Embedded JSON is escaped safely and field values are rendered as text.
- Markdown stays the default output of `/discover:dependency-report`; HTML is opt-in.
- Source analysis stays separate from observed runtime health.

## Open questions

1. **Source of the system summary.** A new contract field, or text the skill writes from the
   README and topology?
2. **"Conditions" versus "requirements".** The counts paragraph says conditions; the cards and
   table say requirements; the health section uses "conditions" for its checks. One word
   should win.
3. **Rollup.** Weakest-of, counts, or both, in the graph and in the table.
4. **Mapping the resilience contract** to the five kinds and four statuses, including what
   "partly" means for each kind, what `not_assessable` shows as, and which items count as able
   to fail.
5. **"Uncaught error"**: add it to discovery, or drop it from the first version.
6. **The "Not found in the source" list** in the gaps section reads close to a judgment, which
   the Markdown report's rules forbid. Keep or remove.
7. **Not yet designed**: a failed scan for a whole type, and the file-level path from code to
   a library that `package_graph` carries.
8. **Issue #196's acceptance criteria** need updating to match these decisions (for example,
   it does not mention the summary, the protection indicators or the pivots).
9. **Prototype not fully verified**: screenshots confirmed it renders without script errors,
   but the filters, pivot, inspector, phone layout and dark theme were not clicked through.

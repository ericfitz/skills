# Dependency HTML report: design (issue #196)

Status: full spec, 2026-12-25. Eric approved the direction shown in the prototype and settled the
open questions the same day.

Prototype: `2026-12-25-dependency-html-report-prototype.html` in this directory, with fictional data
(a made-up system called parcel-shop). It is the reference for layout, colors and interaction. Where
this document differs from it, this document wins.

## Goal

A single-page HTML report of everything a system needs in order to operate: libraries, external
services, settings, secrets and permissions, network connections, and compute and platform. There are
too many items to show at once, so the page opens with a summary and lets the reader drill down. Every
label must make sense to a reasonably technical reader who does not know how the discover skills work.

Use case: Eric, solo, on his own repositories, opening the file locally.

## Decisions Eric made

These are human-made decisions from 2026-12-25.

1. **No superpowers workflow for this design.** It was worked out directly, with a prototype.
2. **The whole graph is the centerpiece** of the Explore section, full width and first in it.
3. **Cytoscape.js with the dagre layout**, read left to right: parts of the system, then what they
   need, then what those need.
4. **A summary of the system under the title**, one or two paragraphs, before the counts.
5. **Counts wording**: "427 conditions must be satisfied for parcel-shop to work".
6. **Every external service has one leaf node, "Transitive dependencies"**, shown when the service is
   expanded. It is not clickable and carries no metadata.
7. **No to-scale bars or count-based shading.** Impact is the interesting scale, and it is not
   measured.
8. **Filter and pivot on impact-related facts**: can fail while running, how many parts rely on it,
   when it is needed, and what protection was found.
9. **Pre-built lifecycle filters**: Build, Startup, Runtime.
10. **A graphical indication of the protection found**, color and shape coded, rolling up so each level
    shows the weakest status beneath it.
11. **The summary is a contract field.** `synthesize` writes it with evidence; the report only renders
    it.
12. **"Conditions" is the word for the things a system needs**, everywhere on the page. The section on
    what can fail while running is called "What must stay true while the app runs", and its entries are
    "checks".
13. **Rollups show the weakest status and a count** beside it, for example "5 of 7 not found".
14. **Protection is mapped by handling kind**, with a fifth status, "Could not check".
15. **Asking for HTML runs `discover:resilience`** when the run has no resilience analysis.
16. **Uncaught errors are left out** of this version. Discovery work is filed as #204. The page never
    says an error is uncaught.
17. **The "Not found in the source" list is removed.** Circular references get their own neutral line.
18. **The page says when a protection result is low confidence.** Symbols, statuses and rollups do not
    change.

## Invocation and files

`/discover:dependency-report [path] [--ref <branch>] [--run <id>] [--html]`

- Without `--html` nothing changes. With it, the skill writes the Markdown as today and then the HTML.
- `/discover:dependency-model` accepts `--html` and passes it on.
- With `--html`, when the run has no sealed `resilience.json`, the skill invokes `discover:resilience`
  by name with `--run <run_id>`, as it already does with `synthesize`.
- It then runs `dependency_report.py --run <run_id>`, which writes `dependencies.html` in the
  run and prints its path. A second run replaces the file.
- The HTML is a run file only and is never copied to `docs/`, like `resilience.html`.

The script reads the run's sealed `synthesis.json` and `resilience.json` and validates both against
their schemas. A file that is missing, invalid or from another run stops it with one
`{"error": ...}` object on standard error and exit 2, leaving any earlier report untouched.

## Contract change

`synthesis.json` gains one optional top-level field:

```json
"system_summary": {
  "paragraphs": ["Parcel-shop is a web storefront for ...", "It runs as three containers ..."],
  "evidence": ["README.md:1", "deploy/k8s/api.yaml:1"]
}
```

`paragraphs` has one or two entries and `evidence` at least one. `synthesize` writes it from the README
and `topology.json`: what the system is for and who uses it, then its parts and where they run. It
states only what those sources say and omits the field when they do not say what the system is. The
report then shows no summary. Older documents stay valid, and `contract_version` does not change.

## What the generator computes

The Python script does every join and decides every fact about a single item, so those rules can be
tested without a browser. The page's script draws, filters and navigates. It also holds the one rollup
function, because boxes roll up over whatever the reader has filtered and grouped.

### Parts and what they rely on

A part (a `components[]` entry) relies on an item when a walk from the part reaches it:

- **Items other than libraries**: the neighbors of the part, and of each service it needs, as
  `derive_health` finds them (every linked item, and network paths reached through other network
  paths). That loop moves out of `derive_health` into a function both use.
- **Libraries**: through `package_graph`, from the part to its files to the libraries they import or
  declare, then along `depends_on`. The walk stays inside one profile (lockfile), so it never joins
  two lockfiles into a route that does not exist. Package nodes match inventory entries by purl, or by
  name and version ignoring a leading `v`, unless their purls are of two types. A package with no entry is
  passed through, and the page names it on the link. The graph draws library arrows from `package_graph` when
  the run has it, otherwise from `graph.edges`.

The walk also gives the shortest route shown in the inspector. For a library the route starts with the
importing file and line; up to five files are listed, then "and N more". Files are not graph nodes.

Items no part reaches are counted in a "Not tied to a part" row and filter, never dropped. With no
components, the "Who needs what" table is replaced by a sentence saying that no parts were identified.

### When an item is needed

| Stage | Items |
|---|---|
| Build | `lifecycle: build`, `on_path` has `build`, and every library |
| Startup | `on_path` has `startup`, and every library with `lifecycle: run` |
| Runtime | `on_path` has `request` or `background`, and libraries with a loading site |
| Not known | none of the above |

An item can have several stages, and a filter matches any of them. Grouping by lifecycle puts it under
its latest one.

### Can fail while running

The test in `references/definitions.md` decides: an item counts when it can fail on its own while the
process is up. `_stands_alone` in `depgraphlib/health.py` already implements it and becomes public:
services, credentials, network paths, resource limits, remote settings and libraries loaded by name.
A setting read at startup does not count, even though both contracts have entries for it. Only items
that can fail show protection.

### Protection

| Column | Handling kinds |
|---|---|
| Time limits and retries | `timeout`, `deadline`, `retry`, `circuit-breaker` |
| Error handling | `fallback`, `validation` |
| Logging and metrics | `metric`, `log` |
| Health check | `health_check` |
| Alarms | `alarm` |

`other` has no column; the inspector lists it under "Other handling found".

A column applies to an item when handling of one of its kinds was found, or when `failure-modes.json`
lists one of its kinds in `floor_kinds` for a failure mode the item has a non-proposed finding for. The
first matching rule decides:

| Status | Rule | Glyph |
|---|---|---|
| Found | a kind in the column is cited by a `covered` finding | filled green circle |
| Partly found | a kind is cited only by `partial` findings, or `synthesis.json` declares a timeout, retry, fallback or health check that no finding cites | half-filled yellow circle |
| Does not apply | the column does not apply | gray dash |
| Could not check | every finding that makes the column apply is `not_assessable`, or the item has no findings | gray ring with a question mark |
| Not found | anything else | empty red ring |

An item that can fail and has no findings was never analyzed: a library loaded by name while running,
because the resilience analysis excludes libraries, or an item of a type whose scan did not finish. All
its columns apply and show "Could not check", or "Partly found" where `synthesis.json` declares the
handling.

A column is low confidence when every finding its status rests on is `confidence: low`; it is not when
no finding decided it (does not apply, never analyzed, or a declaration in synthesis only).

**Rollup.** From weakest: Not found, Partly found, Could not check, Found, Does not apply. The count
beside a glyph is the number of items with that status out of the items the column applies to.

## The page

1. **Title band**: "What <system> needs in order to run", the summary, the counts paragraph, and a
   provenance line with the run id, branch and commit (or "working tree"), date, and that nothing was
   started or contacted.
2. **Six types of condition**: one card per type with its count, a one-line explanation, a breakdown by
   kind, how many can fail while running, and how complete the scan was.
3. **Who needs what**: parts against types. Each number opens the matching items.
4. **Explore everything**: filters, graph, inspector and list, as prototyped.
   - Filters: group by, lifecycle, type, used by, relied on by, protection, can fail while running.
     They apply to the graph and the list. Search applies to the list.
   - The graph starts with the parts and one closed box per group. Boxes, libraries ("+N") and services
     ("+?") open as prototyped.
   - A node or arrow opens the inspector: a one-sentence description, the shortest route, what needs
     it, what it needs, other facts about the same thing, details, protection with evidence, checks,
     where it was found, and the raw record. A low-confidence protection column says so after its
     status, with one line below saying what that means.
   - A part or a closed box shows its weakest status as an outline and a count as text, for example
     "protection not found: 31 of 84". There each item counts once per kind of protection that applies.
   - The list is the keyboard route to every item. Choosing one reveals it in the graph and zooms to it
     and its route, or to the item alone when the route is too long to read at that size.
5. **Protection found in the code**: a table opened by part, type and item, with a glyph and a count in
   each cell. The note that "Not found" means not seen in this repository stays, and it gives how many
   of the analysis's findings are low confidence, when any are.
6. **What must stay true while the app runs**: the checks per part or service, with the declared limit
   or "No limit found in source", and the note that they are read from source, not observed. Checks on
   items that cannot fail while the app runs, mostly settings read at startup, are left out; one line per
   type gives their number and links to it.
7. **Gaps and open questions**: scan completeness per type, assumptions from both the top level and
   each category, and those of the protection analysis, labeled so, and one line for circular references, which says the list may not
   be complete.

Changes from the prototype besides wording:

- The wheel's slices are color only, because a canvas slice cannot be half-filled. The inspector and
  the list show the shapes for the same item.
- On narrow screens each protection row puts its name above its five glyphs. The prototype's table
  overflows there.
- Descriptions say only what the contract supports. The prototype's sentences about what happens when
  a service is slow or an error is not caught are dropped.

### Scans that failed or did not run

| State | Card and table | Headline |
|---|---|---|
| `failed` | "Scan failed", no number | "At least N conditions ...", then which types are missing |
| no entry for the type | "Not scanned", no number | the same |
| `not-applicable` | "Does not apply to this system" | unchanged |
| `discovered`, empty | "None found" | unchanged |

Confidence that is `partial`, `low` or not recorded shows on the card, in the inspector and in the gaps
section. For libraries it covers only the search for places that load a library by name, never the list
itself, so when it is not high their card says "List complete; search for libraries loaded by name
partly complete". No
failed or missing scan is ever shown as zero.

### Plain-language terms

| Contract term | On the page |
|---|---|
| package, service, config | Libraries, External services, Settings |
| security, network, platform | Secrets and permissions, Network connections, Compute and platform |
| component | Part of the system |
| health condition | Check |
| null expectation | No limit found in source |
| assumption | Assumed but not confirmed |
| scan confidence high / partial / low / null | Scan complete / partly complete / incomplete / completeness not recorded |
| `depends_on` / `relates_to` edge | "needs" / "two facts about the same thing" |

## Offline and safe

- One file, opened over `file://`, with no requests: libraries, licenses, styles and data are inline,
  and only system fonts are used.
- A content security policy of `default-src 'none'` with hashes for the page's own styles and scripts.
  Cytoscape injects one style rule unless an element with its id exists, so the page includes an empty
  element with that id and puts the rule in its own styles.
- Data sits in a `<script type="application/json">` block with `<`, `>`, `&`, U+2028 and U+2029
  escaped. The page builds elements and sets text; it never parses values as HTML.
- The footer says the report is only as free of secrets as the contracts it was made from.

A spike on 2026-12-25 confirmed this with the prototype in headless Chrome: no policy violations, all
filters, pivots, the inspector and the shortest route working, and 443 nodes laid out in about 0.7 s.

## Code

| Path (under `discover/`) | Purpose |
|---|---|
| `scripts/dependency_report.py` | Command: load, validate, build the sections, write |
| `scripts/deppagelib/model.py` | Contracts to page data: parts, stages, protection, routes |
| `scripts/deppagelib/app.js`, `app.css` | The page's script and styles, taken from the prototype |
| `scripts/deppagelib/vendor/` | Libraries, their licenses, and a note of versions, sources and SHA-256 |

- Vendored: `cytoscape` 3.35.1 and `cytoscape-dagre` 4.1.0, which has dagre built in. About 490 KB
  together. All are MIT. The three license texts (dagre's included) are embedded in the page.
- `render_page` in `reportlib/page.py` writes the page: it already takes the styles and script, hashes
  them for the policy, and adds the title, navigation and footer. The libraries and `app.js` are passed
  as one script; the data and licenses go in section bodies.
- `scripts/runfiles.py` gains a `dependencies.html` row, and its copies are regenerated.
- `synthesis.schema.json`, its example, and the `synthesize`, `dependency-report` and
  `dependency-model` skills change as described. The rule in `dependency-report` that it adds no facts
  the contract does not carry becomes "the contracts".
- `README.md` and `docs/ARCHITECTURE.md` gain the flag, the file, and the edge from `resilience` to
  `dependency-report`.

`shortcut:` "Open everything" is disabled above 1,000 matching items, with a line asking the reader to
filter first. Time it on tmi-ux (958 items, the largest run at hand) before fixing the number. Upgrade
when one of Eric's repositories needs the whole graph at once.

`shortcut:` the vendored libraries are updated by hand. Upgrade when one has a security advisory that
affects a local file.

## Tests

- **Model** (pytest): each protection rule; which items can fail; stages; parts and routes, including
  two lockfiles that must not be joined; items tied to no part; no components; each scan state.
- **Page and command** (pytest): hostile names stay inert, no external URL is loaded, and an invalid
  input exits 2 and leaves an earlier report alone.
- **Browser** (pytest, skipped when Chrome is not installed): the test appends a driver to the page's
  script, runs headless Chrome with `--dump-dom` on the file, and reads one result element. It checks
  for script errors and policy violations, then opens a box, filters, pivots, checks a rollup, selects
  an item from the list and checks the width at 500 px.
- **By hand**, once before Eric sees it: a report from one real repository in light and dark themes.

## Defaults chosen in this spec

- `--html` adds the HTML to the Markdown rather than replacing it.
- The HTML stays in the run and is not published to `docs/`.
- No filter by lockfile, which the issue asked for. The inspector names each library's lockfiles.
- A protection declared in `synthesis.json` that no finding cites counts as partly found, so the
  inspector never shows a time limit beside "Not found".
- Remediation advice stays in `resilience.html`; this page shows only what was found.

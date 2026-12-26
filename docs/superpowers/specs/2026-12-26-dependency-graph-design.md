# Dependency graph: true library links, two new categories, and a readable page (issue #206)

Status: draft for Eric's approval, 2026-12-26. Decisions labeled **(Eric)** are his; the rest are the
author's calls.

Prototype: `2026-12-26-dependency-graph-prototype.html` in this directory. Its system is made up; only
the npm package names and their links are real. It is the reference for layout and interaction. Where
this document differs from it, this document wins. It replaces the graph part of
`2026-12-25-dependency-html-report-design.md`.

## Problem

Seen on tmi-ux (958 items, 846 of them npm libraries):

1. The library links are wrong. The lockfile records 1,300. syft reports 979 of them, drops the other
   321 (every optional dependency), and adds 294 that do not exist, because it links by name and not
   by version.
2. So 268 libraries have no parent and look top-level, and 306 carry the wrong build or run label
   (a library nothing points at defaults to `run`).
3. The page puts every library under Build and every shipped one under Startup, so the
   build/runtime difference is lost.
4. "Libraries" mixes app libraries with GitHub Actions and Terraform providers, and operating system
   packages are not collected at all.
5. In the graph, numbers on arrows overlap, and "Open everything" takes 2.5 seconds and is unreadable.

Use case: Eric, solo, on his own repositories, opening the file locally. The scale is tmi-ux.

## Goals

- Library links and build/run labels match the lockfile.
- The graph is readable at tmi-ux's size, starts from the parts of the system, and opens step by step.
- App libraries, OS packages, and build and deploy tools are separate categories.

Non-goals: the base image's packages when no image is named; vulnerabilities of OS packages; lockfile
formats other than those below.

## Approaches

**Library links**

1. **Read the links from the lockfile; keep syft for the list of packages. Chosen.** Exact, offline, and
   it fixes the labels too.
2. Add only the missing optional links to syft's. Smaller, but keeps the 294 false ones.
3. Wait for a syft fix. Not in our hands, and older syft versions would stay wrong.

**Where the new categories live**

1. **In the `package` category of the contract, told apart by `ecosystem`; both reports show three
   categories. Chosen.** The six discovery categories, and the resilience, chaos and exposure code
   that lists them, do not change.
2. Two new contract categories, each with its own skill. Touches about 15 more files for the same page.

**OS packages (Eric)**: Dockerfile install lines by default, and an image scan as an option.

**Graph (Eric)**: the prototype, chosen over drawing every arrow, removing "Open everything", and
stopping at the first level (438 items, just as unreadable).

## Part 1: library links and labels

A new `pkggraphlib/lockfiles.py` returns the links of one lockfile as pairs of name and version. It
reads `pnpm-lock.yaml` version 9 (`snapshots`, both `dependencies` and `optionalDependencies`,
with peer suffixes removed and aliases resolved) and `package-lock.json` versions 2 and 3 (nested
`node_modules` lookup). These are the only Node lockfiles in Eric's repositories. The scripts stay standard library only, so pnpm's regular
layout is read line by line.

- For those lockfiles, these links replace syft's. Every other ecosystem keeps syft's.
- An unsupported version or a file that does not parse keeps syft's links, and the assumption that
  `pkggraph.py` already writes says so.
- `package_graph.profiles[].relationships` gains the value `lockfile`.
- One function supplies links to all three users, so they cannot disagree: `pkggraph.py`; the label
  propagation in `pkglifecycle.py`; and `details.depends_on`, which the `package` skill fills by hand
  from syft today and will copy from `pkglifecycle.py`'s output.
- Propagation starts from the version the lockfile resolved for each direct dependency, not from every
  version with that name. A `package.json` declaration resolves the same way, so a direct library pinned
  at several versions (`tslib` in tmi-ux) gets its link.
- A library still without a parent keeps the default `run`; `pkglifecycle.py` prints how many there are, and the
  skill records that as an assumption.

**Build or runtime (Eric).** On the page a library has exactly one stage: Build when its lifecycle is
`build`, Runtime when it is `run`. No library is Startup. "Can fail while running" does not change:
it still means only libraries loaded by name.

## Part 2: categories

| On the page and in `dependencies.md` | `package` entries with `ecosystem` |
|---|---|
| App libraries | everything else |
| OS packages | `apk`, `deb`, `rpm` |
| Build and deploy tools | `github-actions`, `terraform` |

Build and deploy tools are always Build. OS packages follow the same Build or Runtime rule.

**From Dockerfiles (default).** The shared scan gains `os_packages[]`: name, version if given,
ecosystem, build stage, and `file:line`. It reads `RUN` lines that call `apt-get`, `apt`, `apk`, `dnf`,
`microdnf`, `yum` or `tdnf` to install, across line continuations and `&&`.

- A package is `run` when it is installed in the final stage or a stage that one is built `FROM`,
  otherwise `build`.
- A name containing a variable, a URL, a local file, or a here-document is not guessed: it is listed in an assumption.
- Its part of the system is the one whose evidence cites that Dockerfile, by the topology's rules.
- `direct` is true. Its own dependencies are unknown.

`shortcut:` a package installed and removed in the same `RUN` still counts; upgrade when a report
misleads because of it.

**From an image (option).** `--image <ref>` on `discover:dependency-model`, `discover:synthesize` and
`discover:package` runs syft on that image and seals the result as `syft-image.json` in the run.

- Only `apk`, `deb` and `rpm` artifacts are used, with syft's links between them.
- Naming an image is the permission to pull it. Without the option nothing is pulled, and no
  Dockerfile's `FROM` image is ever fetched automatically.
- The reference goes to syft as one argument, never through a shell string, and one that starts
  with `-` is refused.
- If the scan fails, the skill stops and says so; it does not fall back quietly to the Dockerfile.
- A package found in both places is one entry with both pieces of evidence. One found only in the
  image has `direct` false.
- The page's provenance line names the image and its digest. "Nothing was started or contacted"
  becomes "Nothing was started; the image was read".

`shortcut:` one image per run; upgrade when a repository needs several in one report.

When no image was scanned, the OS packages card says "Dockerfile installs only".

## Part 3: the graph

- **Layout.** Parts on the left. Boxes in one stack on the right, in a fixed order, so nothing moves
  sideways or changes places when a box opens. Dagre lays out opened library trees, and the view when 40 or
  fewer items show.
- **Arrows from parts to boxes** are always drawn, open or closed **(Eric)**. Each has its own point on
  the box's edge with its number beside it, so numbers do not overlap. A box grows to fit its arrows. A
  box no part needs has no arrow.
- **Above 40 visible items**, a box lists its items in columns by name, and an arrow to a single item
  appears only when that item or its part is chosen.
- **T circles (Eric)** replace "+N", "+?" and the "Transitive dependencies" box, and decision 6 of the
  earlier design.
  - Solid T: this library, or OS package from an image, needs others. Clicking shows them as a tree, each
    with its own T if it needs more; clicking again hides them. A shared dependency is drawn once.
  - Dashed T: an external service, or an OS package known only from a Dockerfile. Clicking or hovering says that
    this report cannot see what it depends on.
  - No T: nothing further is needed.
- A library's arrows to other libraries are drawn only while its T is open.
- **Filled circle**: runtime library. **Hollow circle**: build only. The key says so.
- "Open everything" becomes "Open every box": first level only. The 1,000-item limit and its note go away.
- The view never starts below 70% zoom. Opening a T brings that item and what it needs into view.
- The inspector offers the same open and close action as the T, so it works from the keyboard. Choosing
  an item in the list still opens the way to it.

For the builder: fit the view to nodes only. Measuring arrows before cytoscape has routed them caches
empty bounds, and the arrows are then not painted.

## Tests

- **Links**: small pnpm 9 and npm 3 lockfiles with an optional dependency, two versions of one name, a
  peer suffix and an alias. An unsupported version keeps syft's links and says so.
- **Labels**: a build tool's optional binary is `build`; the second version of a name is not `run`
  because the first is.
- **OS packages**: continuations, several stages, a variable name, each package manager. An image
  reference starting with `-` is refused.
- **Page model**: the three categories and one stage per library.
- **Browser**: extend the existing test: opening and closing a T, the dashed T's message, arrows from
  parts to an open box, and no overlapping numbers.
- **By hand**, once: tmi-ux. Expect 1,300 links, 59 top-level libraries, and 201 runtime and 645
  build-only npm libraries for the lockfile of the 2026-12-24 run.

## Order

Part 1, then Part 2 from Dockerfiles, then Part 3, then the image option. Each lands on its own and
leaves `main` working. No contract or plugin version changes.

## Defaults chosen in this spec

- 40 items as the point where columns start, and 70% as the lowest starting zoom.
- yarn and pnpm versions before 9 keep syft's links.
- `dependencies.md` gets the same three categories as the page.
- `discover:exposure` ignores OS packages.

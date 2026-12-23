# discover: source-to-package paths in the synthesis contract

Design spec for [#195](https://github.com/ericfitz/skills/issues/195). Date: 2026-12-23.
Decisions labeled **(Eric)** were made by the user; everything else is the author's call.

## Problem

`synthesis.json` links packages to packages and components to services. Nothing links a
first-party file to the package it imports, so no consumer can show
`example-app` → `src/report.py` → `example-client@1.2.3` → `example-codec@4.5.6`.
The inventory also merges a package across lockfiles, so an edge no longer says which lockfile
it came from.

## Goals

- Directed, cited edges from component to file to pinned package to pinned package.
- Every package node and edge belongs to a named profile, so a chain cannot mix the versions of
  two deployments.
- Existing `graph`, `inventory` and `health` are unchanged. An import creates no health state.

Use case: Eric, solo, running discover on his own repos (tmi: Go, tmi-ux: TypeScript,
skills: Python). #196's report is the first planned consumer.

Non-goals: rendering (#196), reachability of functions (`discover:exposure`), import names that
differ from their distribution, languages other than those below.

## Approaches

1. **A script writes a separate `package_graph` section. Chosen (Eric, 2026-12-23).**
   Repeatable, testable against a frozen example, invisible to current consumers.
2. Add the nodes to the existing `graph`: every file becomes a node, which breaks the Mermaid cap
   and every consumer of `graph`.
3. The agent traces imports: could guess `yaml` → PyYAML, but is not repeatable and is slow on
   1,240 Go files.

**Languages (Eric, 2026-12-23):** imports are traced for Python, Go and JS/TS.

## Design

### Script

`discover/scripts/pkggraph.py --run <id>` reads the run's sealed `syft.json`, `topology.json` and
`ids.json`, and the files under `scan_root`. It sets `package_graph` in the run's **draft**
`synthesis.json`, which `synthesize` has just written, and prints a summary of counts. The agent
never copies the section by hand. A second run replaces the section with the same content. A
missing draft, a sealed `synthesis.json` or an unusable input exits 2 with one JSON error and
leaves the draft as it was (`stagedwrite`). When the run has no sealed `syft.json` (the package
scan failed) the script exits 0, writes no section and says so; `synthesize` records an
assumption.

### Contract: optional top-level `package_graph`

    profiles[]  {id, ecosystem, relationships}
    nodes[]     {id, kind, name, version?, profiles?, evidence[]}
    edges[]     {from, to, kind, profile?, evidence[]}

- **Profile**: one lockfile or requirements file; `id` is its repo-relative path. `ecosystem` is
  `python`, `go` or `node`. `relationships` is where its package edges came from: `cataloger`,
  `pip-via`, or `unavailable`. `unavailable` means none were found, never that there are none.
- **Node** `kind`: `component` (the id in `components[]`), `file` (`file:<path>`), or `package`.
  A package's id is syft's purl, which carries the exact version, so two versions are two nodes
  and `inventory` entries can be joined on `details.purl` or on name and version. `profiles` lists
  every profile that pins it.
- **Edge** `kind`: `contains` (component to file), `imports` (file to package), `declares`
  (manifest file to package), `depends_on` (package to package). All but `contains` carry one
  `profile`; the same edge in two profiles is two edges. A consumer following a chain keeps to one
  profile.
- **Evidence** is `path:line`, or the bare path where the source gives no line (syft).

An import that yields no edge is not in the contract. The script prints a count per language, and
`synthesize` records it as one assumption.

`contract_version` stays `1.1.0`: versions move only when Eric declares the feature done.

### Rules

1. **Profiles and packages**: syft artifacts of type `python`, `go-module` and `npm` whose location
   is a known lockfile (`inventorylib.manifests.LOCKFILE_PM`), `go.mod`, or `*requirements*.txt`.
   Any other location, such as a compiled Go binary, is ignored. The profile's own project (the name
   in the `go.mod`, `pyproject.toml` or `package.json` beside it) is not a package. Every other
   pinned package is a node, reachable or not.
2. **Package edges**: syft `dependency-of` where both artifacts are in the same profile. When a
   requirements file has none, its `# via` annotations, block or inline, cited by line. An entry
   starting `-r` or `-c`, a name not pinned exactly once in that file, and an unknown name give no
   edge.
3. **Which profiles govern a file**, source or manifest: those of its ecosystem in the nearest
   ancestor directory that has any. Several there (`requirements-dev.txt`,
   `requirements-service.txt`) each get their own edge.
4. **Imports**, in files `pathclass` calls first-party or test, with languages from
   `depscanlib.source.SOURCE_LANGUAGES`:
   - Python (`ast`): the top-level module equals the distribution name after PEP 503
     normalization. Relative imports and `sys.stdlib_module_names` are skipped, and so is a module
     that also exists beside the importing file, at the repo root or in `src/`: it may be either.
   - Go (line regex): `import "x"` and the lines of an `import (...)` block, aliased or not. The
     longest module path in the profile that prefixes the import path. Standard
     library paths (no dot in the first element) and paths under the own module of any profile are
     skipped.
   - JS/TS (line regex): `import ... from`, `export ... from`, the closing `} from` line of a
     multi-line form, `import 'x'`, `import('x')` and `require('x')`. Lines starting `//` or `*` are
     skipped. The package part of the specifier must equal the package name. Relative and `node:`
     specifiers are skipped. No list of bare built-ins (`fs`): one matches only if the profile pins
     a package of that name.
5. **Declarations**: `pyproject.toml`, `package.json` and `go.mod`, read by `pkglifecycle.py`'s
   existing parsers; a `go.mod` line marked `// indirect` is not a declaration. The line cited is
   the declaration's own: the require line in `go.mod`, the `"name":` line from the dependency
   blocks on in `package.json`, the first quoted name in `pyproject.toml`; else the bare path.
6. **One version only**: an import or declaration of a name that the profile pins at several
   versions (`tslib` in tmi-ux) gives no edge.
7. **Contains**: a file belongs to the component whose evidence file sits in the nearest ancestor
   directory, cited by that evidence entry. Two components at that distance: no edge.
8. A `file` node exists only for a file with an `imports` or `declares` edge, and a `component` node
   only when it contains one.

### Skills

`synthesize` runs the script after **every** save of its draft, then seals: a re-saved draft may have
lost the section, and the agent never writes it by hand. It records one assumption with the counts
of unmatched imports, files in no component, and profiles whose relationships are unavailable. The
schema description of `package_graph` says to query it with a script or `jq`, not to read it into
context; `dependency-report`, which does not render it, says the same.

## Errors and state

A Python file that does not parse yields no edges and is counted in the summary. The script
only writes the draft, atomically. Two overlapping runs write the same content.

## Tests

A frozen example: a component, `src/report.py`, two requirements profiles pinning different
versions of a direct and a transitive package, and recorded syft output. The test walks
`example-app` → file → direct → transitive in each profile, checks that every edge has evidence
and that no chain crosses profiles. Plus one test per language's matching rule, one for cataloger
edges winning over `# via`, one for `unavailable`, and the contract example.

## Defaults chosen

- `shortcut: Python matches by name only (PyYAML's yaml gives no edge), upgrade when the
  unmatched count hides packages in a listed repo`.
- `shortcut: profiles outside a file's ancestor directories never govern it, upgrade when a listed
  repo keeps lockfiles elsewhere`.
- `shortcut: a file outside every component's evidence directory has no component (tmi's api/ and
  internal/), upgrade when topology records component source roots`.

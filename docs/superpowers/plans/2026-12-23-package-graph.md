# Package graph (#195) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `synthesis.json` gains an optional `package_graph` with cited component → file → package → package paths, per lockfile.

**Architecture:** `discover/scripts/pkggraph.py` reads the run's sealed `syft.json`, `topology.json`, `ids.json` and the sources, and sets the section in the draft `synthesis.json`. Two library modules do the work: `pkggraphlib/packages.py` (syft and `# via`) and `pkggraphlib/sources.py` (imports, declarations, components).

**Tech Stack:** Python >= 3.11, standard library only; pytest.

**Spec:** `docs/superpowers/specs/2026-12-23-package-graph-design.md` (read it first; its Rules section is the behavior).

## Global Constraints

- Standard library only; `uv run` for everything; ruff is the linter and formatter, line length 120.
- No plugin script may read the cwd or import `tempfile` (`tests/test_runfiles_structure.py`).
- `contract_version` stays `1.1.0`; no plugin version changes.
- `inventory`, `graph`, `health` and `depgraph.py`/`health.py` output are unchanged.
- Nodes, edges, profiles and evidence are sorted, so two runs write identical bytes.
- Evidence is `path:line`, or the bare path when the source gives no line. Paths are repo-relative, without syft's leading `/`.
- Fail closed: an ambiguous or unknown name yields no edge, never a guess.
- Read only files `repowalk.walk_repo(scan_root)` lists (it drops unsafe symlinks), through `repowalk.read_text`. A path named by `syft.json` that the walk does not list is ignored.

## Review Focus

- A pip file with `\` continuations, `--hash` lines, extras (`foo[bar]==1`), env markers and CRLF endings: `# via` still attaches to the right pin (Task 1).
- Edges that cross files: syft relates two artifacts of different lockfiles; no edge (Task 1).
- A Python file that does not parse: no edges, counted, no crash (Task 2).
- A nested Go module that imports the repo's main module (tmi `test/integration`): no edge and not counted as unmatched (Task 2).
- A second run after the agent re-saved the draft: the same section again, the rest of the draft untouched (Task 3).

---

### Task 1: Profiles, packages and package edges

**Files:**
- Create: `discover/scripts/pkggraphlib/__init__.py`, `discover/scripts/pkggraphlib/packages.py`
- Modify: `pyproject.toml` (add `pkggraphlib` to isort `known-first-party`, beside its sibling libraries)
- Test: `tests/test_pkggraph_packages.py`

**Interfaces:**
- Consumes: `inventorylib.manifests.LOCKFILE_PM`, `repowalk.read_text(root, rel)`
- Produces:
  - `ECOSYSTEMS = {"python": "python", "go-module": "go", "npm": "node"}` (syft type to profile ecosystem)
  - `match_key(ecosystem: str, name: str) -> str`: PEP 503 normalization for `python`, the name unchanged otherwise
  - `@dataclass(frozen=True) Package(id, name, version)`; `id` is syft's purl, unchanged
  - `@dataclass Profile(id: str, ecosystem: str, own_name: str | None, packages: dict[str, list[Package]], relationships: str)` with `only(name: str) -> Package | None`, the package when exactly one version of that name is pinned. `packages` is keyed by `match_key`; `only` takes the raw name and applies `match_key` itself; `own_name` is raw
  - `read_profiles(syft: dict, root: Path, paths: list[str]) -> tuple[dict[str, Profile], list[dict]]`: profiles by id, and `depends_on` edges `{"from", "to", "kind", "profile", "evidence"}`

- [ ] **Step 1: Write failing tests.** Build syft dicts with a small helper `art(id, type, name, version, *paths)` and `rel(dependency, dependent)`; syft's `dependency-of` has `parent` = the dependency and `child` = the dependent. Assert:
  - `test_cataloger_edges_point_from_dependent_to_dependency`: `uv.lock` with client and codec gives one edge client to codec, `profile == "uv.lock"`, `evidence == ["uv.lock"]`, `relationships == "cataloger"`.
  - `test_an_edge_between_two_lockfiles_is_dropped`.
  - `test_only_known_lockfiles_are_profiles`: `/server` (a `go-module` in a binary) and `/site/METADATA` give no profile; `go.mod`, `requirements-dev.txt` and each `LOCKFILE_PM` name do.
  - `test_the_projects_own_package_is_not_a_node`: for `go.mod` `module example.com/app`, `pyproject.toml` `[project] name`, and `package.json` `"name"`; edges from it are dropped too.
  - `test_via_edges_when_the_cataloger_gives_none`: a file with a block (`# via` then `#   example-client`), an inline `# via example-client`, a comma list, `# via -r requirements.in`, `# via -c constraints.txt`, a hash continuation, an extra, a marker and CRLF endings. Exact edges with `path:line` of the annotation line that names the parent; `relationships == "pip-via"`.
  - `test_via_ignores_unknown_and_twice_pinned_names`.
  - `test_cataloger_edges_win_over_via`.
  - `test_no_edges_reads_as_unavailable`.
  - `test_two_versions_of_a_package_are_two_nodes_and_only_returns_none`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_pkggraph_packages.py`. Expected: import error.
- [ ] **Step 3: Implement `packages.py`** per the interfaces and spec rules 1 and 2. Own name: `go.mod` module line, `project.name` or `tool.poetry.name`, or `package.json` `name`, from the file beside the profile, compared through `match_key`.
- [ ] **Step 4: Run** the same command. Expected: all pass. Then `uv run ruff check . && uv run ruff format --check .`.
- [ ] **Step 5: Commit** `feat(discover): read pinned packages and their edges per lockfile (#195)`.

### Task 2: Imports, declarations and components

**Files:**
- Create: `discover/scripts/pkggraphlib/sources.py`
- Test: `tests/test_pkggraph_sources.py`

**Interfaces:**
- Consumes: Task 1's `Profile`, `match_key`; `depscanlib.source.SOURCE_LANGUAGES`; `depscanlib.pathclass.classify_path(root, path)`; `pkglifecycle._pyproject(path, out)`, `_package_json(path, out)`, `_GO_REQUIRE`
- Produces:
  - `read_imports(text: str, language: str) -> list[tuple[str, int]]`: absolute specifiers with their line; raises `SyntaxError` or `ValueError` for Python that does not parse
  - `governing(path: str, profiles: dict[str, Profile], ecosystem: str) -> list[Profile]` (spec rule 3)
  - `trace(root: Path, paths: list[str], profiles: dict[str, Profile]) -> tuple[list[dict], Counter]`: `imports` and `declares` edges from `file:<path>` to a package id, and counts keyed `unmatched:<language>` (one per file and name) and `unparsed` (Python that `ast` rejects)
  - `contain(files: list[str], components: list[dict]) -> tuple[list[dict], int]`: `contains` edges from component id to `file:<path>`, and the number of files in no component

- [ ] **Step 1: Write failing tests.** Assert:
  - `test_python_imports`: `import a.b`, `from c import d`, and one inside a function give `a`, `c` and that one with lines; `from . import x`, `import json` give nothing. `example_client` matches `Example.Client`.
  - `test_a_python_module_that_may_be_first_party_gives_no_edge`: the pinned name also exists as `x.py` or `x/` beside the file, at the root and under `src/` (three cases); the same name elsewhere in the repo still matches.
  - `test_go_imports`: single, aliased, blank (`_`) and block forms; a commented line in a block gives nothing. The longest module path wins (`example.com/a/v2/x` with `example.com/a` and `example.com/a/v2` pinned); `example.com/ab` does not match `example.com/a`; a path whose first element has no dot is standard library. A path under the `own_name` of **any** Go profile (tmi's `test/integration/go.mod` imports the main module) gives no edge and no unmatched count.
  - `test_js_imports`: each form in spec rule 4, a multi-line import cited at its `} from` line, `@scope/pkg/deep` to `@scope/pkg`, `pkg/deep` to `pkg`; relative, `node:fs` and `//` or `*` lines give nothing.
  - `test_the_nearest_directory_with_a_profile_governs`: `svc/uv.lock` governs `svc/a.py`, the root `uv.lock` governs `b.py`; two requirements files in one directory give one edge each; a `go.mod` does not govern a `.py` file.
  - `test_several_versions_give_no_edge` for an import and a declaration.
  - `test_declarations_cite_their_line` for the three manifests. `package.json`: `"name":` searched from the first `dependencies`, `devDependencies` or `optionalDependencies` key on, so a script named `"test": "vitest"` earlier in the file is not cited. `pyproject.toml`: the first line with a quote followed by the name, not followed by `[\w.-]`; poetry's unquoted keys cite the bare path. Both ignore case, because the parsers return lowercased names. Also: an `// indirect` line gives nothing; vendored and generated sources give nothing.
  - `test_repeated_imports_are_one_edge_with_every_line`.
  - `test_unparsable_python_is_counted_not_fatal`: a syntax error and a null byte.
  - `test_contain_picks_the_nearest_component_and_refuses_a_tie`: evidence `cmd/api/main.go:1` holds `cmd/api/x.go`; root evidence holds the rest; two components at one directory give no edge.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_pkggraph_sources.py`. Expected: import error.
- [ ] **Step 3: Implement `sources.py`** per the interfaces and spec rules 3 to 7.
- [ ] **Step 4: Run** the same command and ruff. Expected: all pass.
- [ ] **Step 5: Commit** `feat(discover): trace imports and declarations to pinned packages (#195)`.

### Task 3: Script, contract and skills

**Files:**
- Create: `discover/scripts/pkggraph.py`, `tests/test_pkggraph_run.py`, `tests/fixtures/pkggraph/` (the frozen example: `pyproject.toml`, `src/report.py` that uses what it imports (ruff F401), `requirements-service.txt`, `requirements-dev.txt`, `syft.json`)
- Modify: `discover/references/contracts/synthesis.schema.json`, `discover/references/contracts/examples/synthesis.example.json`, `discover/skills/synthesize/SKILL.md` (Procedure step 6 and the summary), `discover/skills/dependency-report/SKILL.md` (Procedure step 1), `scripts/verify-marketplace.sh` (SCRIPTS), `tests/runfiles_structure.py` (arguments: `--run` is `run`), `tests/test_dependency_model_cli_errors.py` (`JSON_ERROR_CLIS` and `VALID_ARGS`), `docs/ARCHITECTURE.md` (the `synthesize` row and paragraph)

**Interfaces:**
- Consumes: Task 1's `read_profiles`; Task 2's `trace` and `contain`; `depgraph._component_ids(topology, ids)`; `repowalk.walk_repo(root) -> (paths, method)`; `runfiles.load_run/read_json/read_draft/draft_path/sealed_path`; `stagedwrite.write_text`; `jsonargs.JsonErrorParser`
- Produces: `build(run) -> tuple[dict, dict]` (the section, the counts), which needs no draft and builds the nodes: a package cites its profile paths, a component its topology evidence, a file its own path; `main(argv=None) -> int`; CLI `pkggraph.py --run RUN_ID`

- [ ] **Step 1: Write failing tests** with `depgraph_fixtures.build_run(topology=..., target=...)`, `call(module, run_id)` and `runfiles_fixtures.install`; base the draft on `synthesis.example.json`. The fixture's `syft.json` is real `syft scan dir:` output for the fixture directory, reduced to `artifacts` and `artifactRelationships`. `requirements-service.txt` pins example-client 1.2.3 and example-codec 4.5.6, `requirements-dev.txt` pins 1.3.0 and 4.6.0. Assert:
  - `test_the_frozen_example_reproduces_each_profiles_path`: walking edges of one profile gives `component:example-app`, `file:src/report.py`, example-client, example-codec with that profile's versions; no edge joins packages of two profiles; every edge has non-empty evidence and every edge end is a node.
  - `test_the_rest_of_the_draft_is_unchanged_and_a_second_run_is_identical`.
  - `test_the_section_validates_and_seals` through `validate.main`.
  - `test_no_syft_json_writes_nothing_and_exits_0`, naming the reason on stderr.
  - `test_a_sealed_synthesis_exits_2_and_is_unchanged` (`read_draft`'s error covers it; no separate branch).
- [ ] **Step 2: Run** `uv run pytest -q tests/test_pkggraph_run.py`. Expected: import error.
- [ ] **Step 3: Write the schema section** exactly as in the spec's Contract; optional, `additionalProperties: false` throughout, enums for `ecosystem`, `relationships` and both `kind`s. Its description says it is large and to query it with `jq` or a script. Add a small `package_graph` to the example.
- [ ] **Step 4: Implement `pkggraph.py`.** Stdout: one JSON object `{"draft": path, "profiles", "nodes", "edges", "unavailable": [profile ids], "unmatched": {language: n}, "unparsed": n, "files_in_no_component": n}`. Errors: `{"error": ...}` on stderr, exit 2, the pattern of `depgraph.py`.
- [ ] **Step 5: Edit the skills and docs** as the spec's Skills section says. The order in `synthesize`: save the draft, run the script, add the assumption with its counts, save, run the script again, seal; and run it again after any later save. Keep lines within each file's wrap width.
- [ ] **Step 6: Run** `uv run pytest -q tests/test_pkggraph_*.py tests/test_dependency_model_contracts.py tests/test_runfiles_structure.py tests/test_report_skills.py`, ruff, `bash scripts/verify-marketplace.sh`. Then the full gate: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest -q`, `uv run scripts/gen_codex_manifests.py --check`, `bash scripts/verify-marketplace.sh`; the dispatch names a script that runs all five with pytest in parallel shards. Expected: all pass.
- [ ] **Step 7: Commit** `feat(discover): add package_graph to the synthesis contract (#195)`.

After Task 3 the main session calls `build` for the tmi, tmi-ux and skills trees (runs with sealed syft, topology and ids), checks ten edges of each by hand and records the section's size and run time.

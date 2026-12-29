# Call Graph Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task.

**Goal:** `discover:call-graph` stores every Go, Python and JS/TS call of a repository, with an honest outcome, in the run database.

**Architecture:** `discover/scripts/callgraphlib/` has one engine and one extractor per language; `callgraph.py` walks the
files, runs them and stores the result through `runfiles.py`.

**Tech Stack:** Python 3.11+, tree-sitter 0.27.0 with tree-sitter-python 0.25.0, -go 0.25.0, -javascript 0.25.0, -typescript 0.23.2; SQLite; pytest.

**Spec:** `docs/superpowers/specs/2026-12-29-call-graph-design.md`

## Global Constraints

- The spec's outcomes, reasons, table and column names are exact and closed: no other value is ever produced. No source text but the called name is stored.
- When something is not known, the outcome is `unresolved` or `ambiguous`. Never pick a likely target; the prototype does in places, so the spec wins over it.
- `scripts/runfiles.py` is standard library only and runs on Python 3.9; after an edit run `uv run scripts/gen_runfiles.py` and commit the copies.
- Nothing in the target is executed or imported. Only files from the shared walk are read.
- No plugin or contract version changes in these tasks. American English. Lines up to 120 characters.
- Done gate, the five checks started together: `uv run ruff check .`, `uv run ruff format --check .`,
  `uv run pytest -q -n auto --dist worksteal`, `uv run scripts/gen_codex_manifests.py --check`, `bash scripts/verify-marketplace.sh`.

## Review Focus

1. Mutually recursive functions and classes that inherit from each other: the build ends (Task 1).
2. A file with a syntax error in the middle: the calls around it are still recorded (Task 1).
3. The same method name in Python and TypeScript: `name-only` never crosses the language family (Task 3).
4. A repository with none of the languages: a graph with no rows, exit 0 (Task 4).
5. A hostile file nested thousands of levels deep: left out, the rest is built (Task 4).

## Files

| File | Holds |
|---|---|
| `discover/scripts/callgraphlib/model.py` | `Module`, `Class`, `Function`, `Scope`, `Call`, the expression forms |
| `discover/scripts/callgraphlib/engine.py` | `Program`: inference, outcomes, numbering |
| `discover/scripts/callgraphlib/python.py`, `golang.py`, `ecmascript.py` | One extractor each, and its import lookup |
| `discover/scripts/callgraph.py` | Command: walk, extract, resolve, store |

### Task 1: Engine and Python

**Interfaces (produces):**
- `Program(files: Mapping[str, bytes])` where a key is a repository path; `Program.build() -> Graph`.
- `Graph.definitions: list[tuple]`, `Graph.calls: list[tuple]`, `Graph.targets: list[tuple]` in the spec's column order; `Graph.languages: dict` with the counts of the contract; `Graph.skipped: list[tuple[str, str]]`.
- An extractor module has `SUFFIXES`, `FAMILY` (methods of one name are candidates only within it), `extract(program, path, tree)`, `find_module(program, name, module)` and `is_global(name)`. The engine never tests which language it is running; multiple results and other language needs are expression forms in `model.py`.
- Expressions are frozen dataclasses in `model.py`, not bare tuples.

- [ ] Add the five packages to the `dev` group, exact versions.
- [ ] Write failing tests in `tests/test_callgraph_python.py`: a helper builds a graph from `{path: source}` and returns `{(file, line, callee): (outcome, reason, [target names])}`. One test per reason the engine decides, one per Python rule of the spec, and Review Focus 1 and 2.
- [ ] Implement. Commit `feat(discover): resolve Python calls with tree-sitter (#213)`.

### Task 2: Go

- [ ] Failing tests in `tests/test_callgraph_go.py` for each Go rule of the spec, with two modules in one repository, generics, a type declared inside a function, a local function variable, and multiple results.
- [ ] Implement `golang.py`; change the engine only where Go needs a rule that is not a language check. Commit `feat(discover): resolve Go calls (#213)`.

### Task 3: JavaScript and TypeScript

- [ ] Failing tests in `tests/test_callgraph_ecmascript.py` for each rule of the spec, `.js`, `.mjs`, `.cjs`, `.jsx`, `.ts`, `.tsx`, `tsconfig` with comments and trailing commas, re-exports through two files, and Review Focus 3.
- [ ] Implement `ecmascript.py`. Commit `feat(discover): resolve JavaScript and TypeScript calls (#213)`.

### Task 4: Store it, and the skill

**Interfaces (produces):** `runfiles.write_json(run, key, document, tables={name: rows})`, passed on to `_store`; no second storing function; row `call-graph.json`, kind `index`, owner `discover:call-graph`, sealed by its script.

- [ ] Failing tests in `tests/test_callgraph_store.py`: the tables and the document appear together or not at all; a second build is refused; a table of these names that is not ours is refused; a database without the tables still opens; `join` restores the document's copy; Review Focus 4 and 5; a joined run whose tree changed is refused; every file left out is named.
- [ ] Implement the tables in `runfiles.py`, `callgraph.py` (header pins equal to the `dev` group, one test), `call-graph.schema.json`, `examples/call-graph.example.json` made from the small three-language repository in `tests/fixtures/callgraph/`.
- [ ] Extend `run-database.md` with the tables and the spec's three queries, example rows and limits; the existing test that runs its SQL blocks also runs these, on the fixture's graph, with expected rows.
- [ ] Commit `feat(discover): store the call graph in the run database (#213)`.

- [ ] `discover/skills/call-graph/SKILL.md`, `scripts/verify-marketplace.sh`, Codex manifests, `README.md`, `docs/ARCHITECTURE.md` (catalog, graph), `discover/requirements.json` (`uv` text).
- [ ] Commit `feat(discover): add the call-graph skill (#213)`.

### Task 5: Measure (main session)

- [ ] Compare with the Go and TypeScript compilers and with observed Python calls; put the shares in the spec and the contract; one real run of the skill.

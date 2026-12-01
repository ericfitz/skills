# Journey Exposure (`discover:exposure`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `discover:exposure`, which determines which journeys reach which dependencies by path queries over a graphify code graph, emits a versioned contract with an HTML report, and writes journey ids into `required_for` in a copy of the synthesis output.

**Architecture:** A stdlib-only script (`discover/scripts/exposure.py` over `exposurelib/`) builds a graphify graph in the run dir, resolves journey entry points and dependency sites to graph nodes, and runs `graphify path` for every pair against a call-relations-only copy of the graph. The skill's LLM steps resolve leftover names and review unreached pairs between script stages. A last stage copies the synthesis contract with `journey:<id>` added for reachable links; a renderer reuses `reportlib`.

**Tech Stack:** Python >= 3.11 stdlib only (`uv run --script`), graphify CLI (measured on 0.9.123), pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-11-30-journey-exposure-design.md` (issue #54). Executors read both.

**Task 1 is a gate.** Tasks 2 to 9 are conditional on Task 1 ending in PASS. On FAIL the executor stops #54 entirely, commits the measured rates (Task 1, Step 12), and reports; no later task is executed.

## Global Constraints

- Read-only skill: nothing is written into the target repository. The graph is built into the run dir (Design Change 2).
- Factual claims carry `file:line`; inferred but unconfirmed claims go in `assumptions[]`. No secret values anywhere.
- "No path found" is never proof. `not_reached` and `unresolved` links must stay distinguishable from `reachable` in every output, and only `reachable` links reach `required_for`.
- The skill consumes other skills' output by invoking the skill by name or reading the published contract or the well-known `docs/journeys.md`; never by reaching into another plugin's directory.
- Do NOT bump any plugin or contract version. `synthesis.schema.json` gets a description edit only. The new contract starts at `"contract_version": "1.0.0"` (a first value, not a bump).
- Synthesis and discovery outputs are never mutated in place.
- Scripts are stdlib-only with the `uv run --script` header used by `discover/scripts/depgraph.py`, and fail with one `{"error": ...}` JSON object on stderr and exit 2 (`jsonargs.JsonErrorParser`).
- Graph node ids are never constructed. They are looked up in `graph.json` by `source_file`, `source_location` and `label`.
- Tests must pass with no `graphify` binary (CI has none): logic is tested against the recorded fixture graph with an injected path runner; tests that need the binary use `@unittest.skipUnless(shutil.which("graphify"), ...)` or `pytest.mark.skipif`.
- Work on branch `feat/54-journey-exposure`. No pull request, no merge, no push; the final task reports and waits.
- The five CI checks (run from the repo root; every task runs them before its commit and shows each tail):
  `uv run ruff check .` / `uv run ruff format --check .` / `uv run pytest -q` / `uv run scripts/gen_codex_manifests.py --check` / `bash scripts/verify-marketplace.sh`
- Shell and tools: the Bash tool runs zsh (unquoted `$VAR` is not word-split; a bare word starting with `=` is a command path). Python only via `uv run`; never `python`, `pip`, or a hand-activated venv. `ruff` is the only linter and formatter. Search with `rg` and always give an explicit path. Anything beyond a one-liner goes in a script file run with `bash` and `set -euo pipefail`. Any bash script must pass `shellcheck` (SC1091 is the expected note for sourced files). American English in code, comments and docs.

## Measured in the planning session (graphify 0.9.123, sem 0.30.1)

These are facts the tasks build on. Task 1 re-measures the ones marked "pilot".

- **Build.** `GRAPHIFY_OUT=<abs dir> graphify update <root>` writes `<abs dir>/graph.json` and nothing into `<root>`. Exit 1 when `<root>` is missing. This repo: 369 files, 5,819 nodes, 9,799 links, about 3 seconds.
- **Graph shape.** `graph.json` keys: `directed`, `multigraph`, `graph`, `hyperedges`, `nodes`, `links`. Node: `id`, `label`, `source_file` (repo-relative), `source_location` (`"L<start line>"`, no end line), `file_type`, `_callable`. Link: `source`, `target`, `relation`, `source_file`, `source_location`, `confidence`.
- **Node ids** look like `discover_scripts_depgraphlib_health_derive_health` (path with separators and dots as `_`, extension dropped, symbol lowercased), file nodes like `discover_scripts_depgraph` (label `depgraph.py`, `L1`), methods like `discover_scripts_jsonargs_jsonerrorparser_error` (label `.error()`). Function labels end in `()`. Shell functions have `()` labels but `_callable` is null. YAML and JSON keys are nodes with `file_type: "code"` and no function-like node in the file. A decorated Python function's node is at the `def` line, not the decorator line.
- **Relations** in this repo: `contains` 3324, `calls` 2846, `method` 1575, `rationale_for` 559, `imports` 523, `references` 457, `imports_from` 345, `defines` 50, `uses` 47, `indirect_call` 33, `inherits` 33, `declares` 7. `indirect_call` (INFERRED) covers callback registration: `p.set_defaults(func=cmd_run)` and `router.add("GET", "/x", handler)`.
- **`graphify path "<A>" "<B>" --graph <file>`** prints text only. Exit 0 with `Shortest path (N hops):` then one hop line then `Path confidence: ...`; exit 0 with `No directed path found between ...` when there is none; exit 3 (stderr) when a name is ambiguous or both names resolve to one node; exit 4 (stderr) `No node matching '<x>' found.`. About 0.2 seconds per query on this repo's graph.
- **The default directed search adds a reverse hop for every `contains` edge** (graphify `cli.py`, the `#3878` block). Any two symbols in one file therefore connect: `_sort_key() <--contains-- depgraphlib/health.py --contains--> is_anchor()` although neither calls the other. A copy of `graph.json` with only call-like links, passed with `--graph`, removes this (Design Change 1).
- **Site attribution.** Over 843 distinct call sites in non-test `.py`/`.sh` files, the `calls` link whose `source_file` and `source_location` equal the site names exactly one source node, every time. "Nearest preceding function" alone is right for 812 of 874 call links (92.9%); 57 of the misses are module-level calls. A module-level call to an external name (`CLIENT = statsd.StatsClient(...)`) has no link at all.
- **sem.** `sem graph --json` gives entities with `startLine`/`endLine` and 3,270 `calls` edges. On the 110-pair pilot below its call graph reaches exactly the pairs graphify reaches. Its exact ranges match the link source for 817 of 817 call sites, which the link-match rule above also achieves without sem. sem writes telemetry under `~/.sem`.
- **Pilot (hand-picked node ids; resolution not measured).**

| Repo | Graph | Static recall | Overall recall | False `reachable` |
|---|---|---|---|---|
| fixture (Task 1) | call-only | 5/5 | 5/7 | 0/13 |
| fixture (Task 1) | raw | 5/5 | 6/7 | 5/13 |
| this repo | call-only | 9/9 | 9/12 | 0/98 |
| this repo | raw | 9/9 | 9/12 | 0/98 |

  The three misses here are `bump.py` reaching adapters through `importlib.import_module` at `dependencies/scripts/bumplib/dispatch.py:26`.

## Design changes and resolved gaps (author's calls; need Eric's sign-off)

Status: PROPOSED. Task 2 does not start until the main session has Eric's approval of Design Changes 1 to 4, recorded in the spec.

1. **Design Change 1: `reachable` means a path in a call-only copy of the graph.** The spec says "`graphify path` connected". Plain `graphify path` connects same-file symbols (above), which made 5 of 13 unrelated fixture pairs `reachable`. The script still uses `graphify path`, with `--graph <run_dir>/graph.calls.json` holding only links whose relation is in `CALL_RELATIONS`. When the call-only query finds nothing, the raw graph is queried too and a hit is kept on the `not_reached` link as `structural_hint`. Trade-off: module-level clients and dynamic imports are `not_reached` (with a hint for the former) instead of `reachable`.
2. **Design Change 2: the graph is built into `<run_dir>/graphify-out` with `GRAPHIFY_OUT`,** not by `graphify update .` in the target. The spec's command writes `graphify-out/` into the target tree (not read-only) and graphify's shrink guard can leave an old `graph.json` in place. A fresh build per run cannot be stale.
3. **Design Change 3: dependency sites.** `service.schema.json` has no "client construction site" field. Sites are `dependencies[].evidence[]` plus `details.used_by[].evidence[]` for `run` services, and `details.loading_sites[].evidence[]` for packages. The dependency universe is every `run` service plus every package with a loading site. A site whose file has no function-like node and no call-like link (compose, manifests) is skipped as `not_code` and is outside the resolution denominator. A dependency with no code site gets `unresolved` links, never `not_reached`.
4. **Design Change 4: `required_for` rule.** For a `reachable` link (journey J, dependency D), `journey:<J>` is appended to every condition under the health entry whose `service_id == D`, and to every condition anywhere whose `subject_id == D`.
5. **Resolved gap: reviews never change a status.** `corroborated` means the reviewer read the code and agrees no route exists; `uncorroborated` means a route is found or suspected. A `not_reached` link whose review is `none` or `uncorroborated` is listed in `assumptions[]`, grouped as one assumption per journey.
6. **Resolved gap: the report always defaults to `<run_dir>/exposure.html`** (`--out` overrides), so the target tree is never written for any run.
7. **Spec error:** the spec says the synthesis example "already shows" journey ids in `required_for`. It does not (`rg -n journey discover/references/contracts/examples/synthesis.example.json` finds nothing). The example is left alone; `synthesize` never writes journey ids.
8. **Not in CLAUDE.md's checklist:** `tests/discover_origins.py` lists every discover skill and schema, and `tests/test_dependency_model_coupling.py` pins the `verify-marketplace.sh` skill list. Both are updated here.
9. **sem:** decided by Task 1, Step 10. This plan covers the "not adopted" branch, which the pilot predicts. If Task 1 adopts sem, stop after Task 1 and report: the resolver needs a design addition.

## Review Focus

1. `docs/journeys.md` exists but its trailing json block is missing or malformed: the run must fail naming the file, never fall back to candidates and mislabel `journey_source`. Test in Task 3.
2. A dependency whose only evidence is non-code (`docker-compose.yml:3`) or a bare path (`go.mod`): links are `unresolved` with end `dependency`, not `not_reached`, and the site is outside the resolution statistics. Tests in Tasks 1 and 5.
3. `graphify` absent, failing, or printing something unrecognized; exit 3 or 4 for one pair: build failures exit 2 with the install hint, an unknown output is an error, and exit 3 or 4 makes that site `unresolved`. Tests in Tasks 1 and 5.
4. The LLM-edited resolution file names a node id that is not in the graph, or an unknown `resolved_by`: `link` exits 2 naming every offender. Test in Task 5.
5. `enrich` given an exposure contract from a different target or ref than the synthesis file, or run twice: mismatch exits 2 and writes nothing; a second run is byte-identical. Tests in Task 6.

## File Structure

| File | Responsibility |
|---|---|
| `discover/scripts/exposurelib/codegraph.py` | build the graph, load it, write the call-only copy, resolve a `file:line` site to a node |
| `discover/scripts/exposurelib/pathquery.py` | run `graphify path`, parse its output |
| `discover/scripts/exposurelib/entrypoints.py` | entry-point string and evidence anchors to a node |
| `discover/scripts/exposurelib/journeys.py` | read `docs/journeys.md` or a journeys contract |
| `discover/scripts/exposurelib/sites.py` | dependency sites from a synthesis document |
| `discover/scripts/exposurelib/contract.py` | links, statistics, assumptions, review application |
| `discover/scripts/exposurelib/enrich.py` | the `synthesis.exposure.json` document |
| `discover/scripts/exposurelib/jsonio.py` | `read_json`, `write_json_atomic` |
| `discover/scripts/exposure.py` | CLI: `resolve`, `link`, `review`, `enrich` |
| `discover/scripts/reportlib/page.py`, `output.py` | page shell and atomic writer, extracted from `render.py` and `profile_report.py` |
| `discover/scripts/reportlib/exposure.py`, `discover/scripts/exposure_report.py` | exposure HTML renderer and its CLI |
| `discover/references/contracts/exposure.schema.json`, `examples/exposure.example.json` | the contract |
| `discover/skills/exposure/SKILL.md` | the skill |
| `tests/exposure_fixture.py`, `tests/exposure_gate.py`, `tests/fixtures/exposure/*` | fixture repo, gate harness, recorded graph and labeled gate input |

---

### Task 1: Feasibility gate

**Files:**
- Create: `discover/scripts/exposurelib/__init__.py` (empty), `codegraph.py`, `pathquery.py`, `entrypoints.py`
- Create: `tests/exposure_fixture.py`, `tests/exposure_gate.py`, `tests/fixtures/exposure/fixture_graph.json`, `tests/fixtures/exposure/gate_skills.json`
- Create: `tests/test_exposure_codegraph.py`, `tests/test_exposure_pathquery.py`, `tests/test_exposure_entrypoints.py`, `tests/test_exposure_gate.py`
- Create: `docs/superpowers/decisions/<run date>-journey-exposure-feasibility.md`
- Modify: `pyproject.toml` (`known-first-party` gains `"exposurelib"`)

**Interfaces (produced; later tasks rely on these exact names):**

```python
# exposurelib/codegraph.py
CALL_RELATIONS = ("calls", "indirect_call", "inherits", "method", "references", "uses")
class GraphBuildError(RuntimeError): ...
@dataclass(frozen=True)
class Node: id: str; label: str; file: str; line: int | None; function_like: bool
@dataclass(frozen=True)
class SiteResolution:
    node_id: str | None
    resolved_by: str | None      # "edge" | "enclosing"
    reason: str | None           # "malformed" | "file_not_in_graph" | "not_code"
class CodeGraph:
    path: Path
    nodes: dict[str, Node]
    def functions_in(self, file: str) -> list[Node]: ...      # function-like, sorted by line
    def file_node(self, file: str) -> Node | None: ...
    def named(self, bare_name: str) -> list[Node]: ...         # function-like nodes whose label, stripped of "." and "()", equals bare_name
    def site_node(self, site: str) -> SiteResolution: ...
def build_graph(root: Path, out_dir: Path, run=subprocess.run) -> Path      # returns out_dir / "graph.json"
def graphify_version(run=subprocess.run) -> str
def load_graph(graph_json: Path) -> CodeGraph
def write_calls_graph(graph_json: Path, out: Path) -> Path

# exposurelib/pathquery.py
class PathQueryError(RuntimeError): ...
@dataclass(frozen=True)
class PathResult:
    outcome: str                 # "path" | "no_path" | "ambiguous" | "no_node"
    hops: int | None
    text: str | None             # the hop line, stripped
    confidence: str | None       # "EXTRACTED" | "INFERRED" | "AMBIGUOUS" | None
def parse_path_output(returncode: int, stdout: str, stderr: str) -> PathResult
def graphify_path(source_id: str, target_id: str, graph: Path, run=subprocess.run) -> PathResult

# exposurelib/entrypoints.py
@dataclass(frozen=True)
class EntryResolution:
    node_id: str | None
    resolved_by: str | None      # "heuristic"
    reason: str | None           # "no_match" | "ambiguous"
    candidates: tuple[str, ...]  # node ids, for the LLM step
def resolve_entry(graph: CodeGraph, root: Path, entry_point: str, evidence: Sequence[str]) -> EntryResolution

# tests/exposure_fixture.py
FIXTURE_FILES: dict[str, str]
RECORDED_GRAPH: Path                                   # tests/fixtures/exposure/fixture_graph.json
def line_of(rel: str, needle: str) -> int              # 1-based line of the only line in FIXTURE_FILES[rel] containing needle
def fixture_gate() -> dict                             # labeled gate input, same shape as gate_skills.json
def fake_build(root: Path, out_dir: Path, run=None) -> Path     # copies RECORDED_GRAPH to out_dir/graph.json
def bfs_runner(source_id: str, target_id: str, graph: Path, run=None) -> PathResult
```

`node.function_like` is `_callable is True or label.endswith("()")`.

`site_node` rules, in order: (1) not `<file>:<int>` gives `malformed`; (2) no node has that `source_file` gives `file_not_in_graph`; (3) the file has no function-like node and is the `source_file` of no `CALL_RELATIONS` link gives `not_code`; (4) `calls` or `indirect_call` links (only these two: a `method` link sits on the method's `def` line with the class as its source) with that `source_file` and `source_location == "L<line>"` naming exactly one distinct source give that source, `edge`; (5) the function-like node in the file with the greatest line `<=` the site line, `enclosing`; (6) otherwise the file node, `enclosing`.

`graphify_path` returns `PathResult("path", 0, None, None)` without running anything when the two ids are equal (graphify exits 3 for that case), and passes ids only, never labels.

`resolve_entry` rules; the first rule that yields exactly one node wins, a rule that yields several distinct nodes returns `ambiguous` with them as `candidates`, and no rule matching returns `no_match`:
1. `entry_point` is a node id.
2. `entry_point` is `<path>::<symbol>`, or a path that is a `source_file`: the named function in that file; for a bare path its `main` function, else the file node.
3. Evidence anchors: each `file:line` in `evidence` whose file has function-like nodes. Evidence is curated per journey, so it is tried before any text search.
4. Literal search: the longest whitespace-separated token of `entry_point` containing `/`, else the whole string, searched as a complete quoted string literal in every file that has function-like nodes (read under `root`). Each hit line is an anchor.

An anchor at line L of file F resolves to: (a) the function-like node starting at L; else (b) when the stripped line starts with `@`, the first function-like node of F starting in lines L+1 to L+3; else (c) every name on the line not immediately followed by `(` that `graph.named()` knows, preferring nodes in F; else nothing. The enclosing function of a registration line is never used: it reaches every handler.

**Fixture repository** (`FIXTURE_FILES`; the statements below are load-bearing, line numbers are not, because tests use `line_of`). Write every function body on its own line or lines below its `def`, as the pilot fixture did; a registration call sharing a line with a `def` would resolve to the wrong node:

| File | Content |
|---|---|
| `app/__init__.py`, `app/providers/__init__.py` | empty |
| `app/router.py` | `ROUTES = {}`; `def route(method, path)` returning an inner `register(handler)`; `def add(method, path, handler)` |
| `app/routes.py` | `from app import orders`; `from app.router import route`; `@route("POST", "/orders")` directly above `def create_order(request): return orders.place(request)`; `@route("POST", "/orders/{id}/cancel")` above `def cancel_order(request, order_id): return orders.cancel(order_id)`; `@route("GET", "/healthz")` above `def healthz(request): return {"ok": True}` |
| `app/admin.py` | `from app import db, router`; `def export_report(request): return db.connect().execute("select 1")`; `def register(): router.add("GET", "/admin/report", export_report)` |
| `app/orders.py` | `def place(request)` calling `db.connect()`, `cache.client()`, `payments.charge(...)`, `metrics.incr(...)`; `def cancel(order_id)` calling only `db.connect()` |
| `app/db.py` | `import psycopg`; `def connect(): return psycopg.connect(DSN, connect_timeout=5)` |
| `app/cache.py` | `import redis`; `def client(): return redis.Redis(host="cache", port=6379)` |
| `app/payments.py` | `def charge(provider, amount)`: `module = importlib.import_module(f"app.providers.{provider}")` then `return module.submit(amount)` |
| `app/providers/stripe.py` | `def submit(amount): return requests.post("https://api.stripe.com/v1/charges", ...)` |
| `app/metrics.py` | module-level `CLIENT = statsd.StatsClient("statsd", 8125)` above `def incr(name): CLIENT.incr(name)` |
| `cli.py` | `def export(args): return db.connect().execute(...)`; `def build_parser()` containing `p_export.set_defaults(func=export)`; `def main(argv=None)` calling `build_parser()` then `args.func(args)` |
| `docker-compose.yml` | `services:` with `db:` (`image: postgres:16`) and `smtp:` (`image: mailhog/mailhog`) |

Fixture gate input (`fixture_gate()`):

| Journey | `entry_point` | `evidence` | Expected node (`file`, `name`) |
|---|---|---|---|
| J1 | `POST /orders` | `[]` | `app/routes.py`, `create_order` |
| J2 | `POST /orders/{id}/cancel` | `[]` | `app/routes.py`, `cancel_order` |
| J3 | `GET /healthz` | `[]` | `app/routes.py`, `healthz` |
| J4 | `GET /admin/report` | `[]` | `app/admin.py`, `export_report` |
| J5 | `orders-cli export` | `["README.md:3", "cli.py:<line_of set_defaults>"]` | `cli.py`, `export` |
| J6 | `Settings page > Export button` | `[]` | none (`expect_resolved: false`) |

| Dependency | Sites | Expected site node |
|---|---|---|
| `service:postgres` | `docker-compose.yml:<line_of postgres:16>`, `app/db.py:<line_of psycopg.connect>` | first is `not_code`; `connect` |
| `service:redis` | `app/cache.py:<line_of redis.Redis>` | `client` |
| `service:stripe-api` | `app/providers/stripe.py:<line_of requests.post>` | `submit` |
| `service:statsd` | `app/metrics.py:<line_of StatsClient>` | file node `metrics.py` |

Truly reachable pairs (all others are not): J1 to postgres, redis, stripe-api (`blind_spot: "dynamic-import"`), statsd (`blind_spot: "module-level"`); J2, J4, J5 to postgres.

**This repository's gate input** (`tests/fixtures/exposure/gate_skills.json`; lines as of commit f6ea293, each carrying `expect_text` that the harness checks before measuring):

| Journey | `entry_point` | Code evidence (`expect_text: "def main"`) |
|---|---|---|
| bump | `/dependencies:bump` | `dependencies/scripts/bump.py:31` |
| cats | `/test-api-fuzzing:run` | `test-api-fuzzing/scripts/cats_tool.py:705` |
| gh-issues | `/issues:backlog` | `issues/scripts/gh-issues.py:167` |
| refresh-gh | `refresh_gh_projects.py` | `issues/scripts/refresh_gh_projects.py:291` |
| env-check | `/environment:check` | `environment/scripts/env_check.py:581` |
| depscan | `/discover:service` | `discover/scripts/depscan.py:33` |
| profile-report | `/discover:project-report` | `discover/scripts/profile_report.py:52` |
| find-specs | `/test-api-workflows:init` | `test-api-workflows/scripts/find_specs.py:154` |
| depgraph | `/discover:synthesize` | `discover/scripts/depgraph.py:45` |
| pkglifecycle | `/discover:package` | `discover/scripts/pkglifecycle.py:217` |

Every journey's `evidence` also lists `README.md:88`, which must be ignored. The expected node is `main` in the evidence file.

| Dependency | Site (`expect_text: "subprocess."`) | Expected site node |
|---|---|---|
| `service:github-codehost` | `dependencies/scripts/bumplib/codehosts/github.py:115` | `_run` |
| `service:github-tracker` | `dependencies/scripts/bumplib/trackers/github.py:34` | `_run` |
| `service:go-toolchain` | `dependencies/scripts/bumplib/ecosystems/go.py:256` | `_run` |
| `service:cats` | `test-api-fuzzing/scripts/catslib/runner.py:813` | `execute` |
| `service:cats-token-hook` | `test-api-fuzzing/scripts/catslib/runner.py:283` | `resolve_token` |
| `service:github-issues` | `issues/scripts/gh-issues.py:22` | `run_gh` |
| `service:github-projects` | `issues/scripts/refresh_gh_projects.py:64` | `_run` |
| `service:probe` | `environment/scripts/env_check.py:299` | `run_probe` |
| `service:git-ls-files` | `discover/scripts/repowalk.py:72` | `_git_files` |
| `service:git-rev-parse` | `discover/scripts/depscanlib/run.py:37` | `_resolve_commit` |
| `service:rg` | `test-api-workflows/scripts/find_specs.py:54` | `_rg_candidates` |

Truly reachable pairs (12; all others are not): bump to github-codehost, github-tracker, go-toolchain (all three `blind_spot: "dynamic-import"`); cats to cats and cats-token-hook; gh-issues to github-issues; refresh-gh to github-projects; env-check to probe; depscan to git-ls-files and git-rev-parse; find-specs to rg; pkglifecycle to git-ls-files.

Gate input shape: `{"journeys": [{"id", "entry_point", "evidence": [], "expect_resolved": bool, "expect_node": {"file", "name"} | null, "expect_text": str | null}], "dependencies": [{"id", "sites": [{"site", "expect_node": {"file", "name"} | null, "expect_text": str | null}]}], "reachable": [{"journey", "dependency", "blind_spot": str | null}]}`.

**Thresholds (numeric; PASS only when all five hold on both repositories, measured on the call-only graph):**

| # | Measure | Pass |
|---|---|---|
| Threshold 1 | code sites resolved to the expected node / code sites | >= 0.90 |
| Threshold 2 | entry points resolved by `resolve_entry` to the expected node / entry points with `expect_resolved: true`; and entry points resolved to a wrong node | >= 0.60; exactly 0 |
| Threshold 3 | static recall: pairs reported `path` / truly reachable pairs with `blind_spot: null` | >= 0.90 |
| Threshold 4 | false `reachable`: pairs reported `path` / pairs not truly reachable | <= 0.05 |
| Threshold 5 | overall recall: pairs reported `path` / all truly reachable pairs | >= 0.60 |

Thresholds 3 to 5 use the expected node for any end the heuristics did not resolve, so the engine is measured independently of resolution; pairs of a journey with no expected node (J6) are excluded. A site labeled not-code must come back `not_code`; it is outside the Threshold 1 denominator when it does and counts as a miss when it does not. The fixture composition and the labels above are fixed by this plan; do not tune them to pass.

- [ ] **Step 1: Write `tests/exposure_fixture.py` data** (`FIXTURE_FILES`, `line_of`, `fixture_gate`) and `tests/fixtures/exposure/gate_skills.json` from the tables above.

- [ ] **Step 2: Record the fixture graph.** Add `record` to `tests/exposure_gate.py`: materialize `FIXTURE_FILES` with `tests/repobuilder.build_repo` in a temp dir, run `GRAPHIFY_OUT=<tmp>/out graphify update <tmp>/repo`, and write `tests/fixtures/exposure/fixture_graph.json` keeping the six top-level keys, node keys `id,label,source_file,source_location,file_type,_callable`, and link keys `source,target,relation,source_file,source_location,confidence`, sorted, indent 1.

Run: `uv run tests/exposure_gate.py record`
Expected: the file exists; it contains node `app_routes_create_order` and a link `cli_build_parser` `indirect_call` `cli_export`. If either is absent, stop and report: the graphify version differs from the one this plan measured.

- [ ] **Step 3: Write failing codegraph tests** (`tests/test_exposure_codegraph.py`, pytest functions, `sys.path` preamble as in `tests/test_dependency_model_contracts.py`):

```python
def test_site_on_a_call_line_resolves_by_edge():
    r = G.site_node(f"app/db.py:{line_of('app/db.py', 'psycopg.connect')}")
    assert (G.nodes[r.node_id].label, r.resolved_by) == ("connect()", "edge")
def test_module_level_site_resolves_to_the_file_node():
    r = G.site_node(f"app/metrics.py:{line_of('app/metrics.py', 'StatsClient')}")
    assert G.nodes[r.node_id].label == "metrics.py" and r.resolved_by == "enclosing"
def test_site_inside_a_function_without_a_link_uses_the_enclosing_function(): ...   # app/orders.py "return conn.execute" -> place()
def test_compose_site_is_not_code():           # reason == "not_code", node_id is None
def test_bare_path_site_is_malformed():        # G.site_node("go.mod").reason == "malformed"
def test_unknown_file_is_file_not_in_graph():
def test_calls_graph_keeps_only_call_relations(tmp_path):
    doc = json.loads(write_calls_graph(RECORDED_GRAPH, tmp_path / "c.json").read_text())
    assert {l["relation"] for l in doc["links"]} <= set(CALL_RELATIONS) and doc["nodes"]
def test_build_graph_sets_graphify_out_and_returns_graph_json(tmp_path):   # fake run records env["GRAPHIFY_OUT"] and argv == ["graphify", "update", str(root)]
def test_build_graph_without_binary_names_the_install_command(tmp_path):   # run raises FileNotFoundError -> GraphBuildError containing "uv tool install graphifyy"
def test_build_graph_nonzero_exit_or_missing_output_raises(tmp_path):
```

- [ ] **Step 4: Run them.** `uv run pytest tests/test_exposure_codegraph.py -q`. Expected: FAIL, `ModuleNotFoundError: exposurelib`.

- [ ] **Step 5: Implement `codegraph.py`** per the Interfaces block; add `"exposurelib"` to `known-first-party` in `pyproject.toml`. Run the same command. Expected: PASS.

- [ ] **Step 6: Path query tests, then implementation** (`tests/test_exposure_pathquery.py`). Recorded outputs, verbatim from graphify 0.9.123:

```python
FOUND = ("Shortest path (3 hops):\n  main() --calls [EXTRACTED]--> build_parser() --indirect_call [INFERRED 0.85]--> "
         "cmd_run() --calls [EXTRACTED]--> execute()\nPath confidence: INFERRED (weakest hop 2: indirect_call, score 0.85)\n")
NONE = "No directed path found between 'a' and 'b'. Re-run with --undirected to search ignoring edge direction.\n"
def test_found():
    r = parse_path_output(0, FOUND, "")
    assert (r.outcome, r.hops, r.confidence) == ("path", 3, "INFERRED") and r.text.startswith("main() --calls")
def test_no_path_is_exit_zero():   assert parse_path_output(0, NONE, "").outcome == "no_path"
def test_exit_3_is_ambiguous():    assert parse_path_output(3, "", "Ambiguous: 'main()' matches 19 nodes in different files.\n").outcome == "ambiguous"
def test_exit_4_is_no_node():      assert parse_path_output(4, "", "No node matching 'zzz' found.\n").outcome == "no_node"
def test_unrecognized_output_raises():   # (0, "something new\n", "") and (1, "", "boom") -> PathQueryError naming the exit code
def test_same_node_is_a_zero_hop_path_without_running():
def test_graphify_path_argv():     # ["graphify", "path", "a", "b", "--graph", str(graph)]
```

Run: `uv run pytest tests/test_exposure_pathquery.py -q`. Expected: FAIL, then PASS after implementing `pathquery.py`.

- [ ] **Step 7: Entry-point tests, then implementation** (`tests/test_exposure_entrypoints.py`; the repo is materialized from `FIXTURE_FILES` under `tmp_path`):

```python
@pytest.mark.parametrize("entry,evidence,label", [
    ("POST /orders", [], "create_order()"),                 # decorator line -> next def; "/orders" must not match "/orders/{id}/cancel"
    ("POST /orders/{id}/cancel", [], "cancel_order()"),
    ("GET /admin/report", [], "export_report()"),           # handler named on the registration line
    ("orders-cli export", ["README.md:3", f"cli.py:{line_of('cli.py', 'set_defaults')}"], "export()"),
    ("cli.py", [], "main()"), ("cli.py::export", [], "export()"),
])
def test_resolves(entry, evidence, label, repo): ...
def test_ui_entry_without_evidence_is_no_match(repo):       # "Settings page > Export button" -> node_id None, reason "no_match"
def test_two_anchors_naming_different_handlers_are_ambiguous(repo):   # evidence = the two decorator lines -> reason "ambiguous", both ids in candidates
def test_registration_function_is_never_the_answer(repo):   # evidence = admin.py "def register" body line -> export_report(), not register()
```

Run: `uv run pytest tests/test_exposure_entrypoints.py -q`. Expected: FAIL, then PASS after implementing `entrypoints.py`.

- [ ] **Step 8: Gate harness tests, then implementation.** `tests/exposure_gate.py`:

```python
THRESHOLDS = {"sites": 0.90, "entries": 0.60, "wrong_entries": 0, "static_recall": 0.90, "false_reachable": 0.05, "overall_recall": 0.60}
def check_expect_text(root: Path, gate: dict) -> list[str]        # "<file>:<line> does not contain <text>" per offender
def measure(root: Path, gate: dict, work: Path, build=build_graph, runner=graphify_path) -> dict
def verdict(result: dict) -> dict                                 # {"threshold_1": bool, ..., "threshold_5": bool, "pass": bool}
def sem_site_disagreements(root: Path, graph: CodeGraph, sites: list[str], run=subprocess.run) -> dict   # {"measured": bool, "sites": n, "disagreements": k}
```

`sem_site_disagreements` runs `sem graph --json <root>` and, per site, takes the innermost `function` or `class` entity whose `startLine..endLine` contains the line. A site agrees when graphify resolved it to the file node and sem has no containing entity, or when both name the same file and bare name; anything else is a disagreement. With no `sem` on PATH it returns `{"measured": False, ...}`.

`measure` returns `{"repo", "graphify_version", "sites": [k, n], "entries": [k, n], "wrong_entries": k, "calls": {"static_recall": [k, n], "overall_recall": [k, n], "false_reachable": [k, n]}, "raw": {same three}, "seconds_per_query": float, "pairs": [...], "sem": {...}}`. CLI: `run --root R --input G.json --out RESULT.json [--sem]` and `fixture --out RESULT.json [--sem]`; prints at most eight summary lines; exit 0 PASS, 1 FAIL, 2 error. `bfs_runner` (in `tests/exposure_fixture.py`) is a breadth-first search over the given graph file that follows links forward and also follows `contains` links backward, which reproduces graphify on both the raw and the call-only graph.

```python
def test_fixture_measure_matches_the_pilot(tmp_path):
    r = measure(repo, fixture_gate(), tmp_path, build=fake_build, runner=bfs_runner)
    assert r["calls"] == {"static_recall": [5, 5], "overall_recall": [5, 7], "false_reachable": [0, 13]}
    assert r["raw"]["false_reachable"] == [5, 13] and r["wrong_entries"] == 0
def test_verdict_boundaries():        # 0.90 passes, 0.899 fails; one wrong entry fails threshold_2 even at 1.0
def test_stale_gate_input_fails_fast(tmp_path):   # expect_text mismatch -> exit 2 naming file:line, nothing measured
def test_sem_module_level_site_agrees_with_the_file_node():      # fake run returns entities for app/metrics.py; the StatsClient site -> disagreements == 0
def test_sem_different_enclosing_name_is_a_disagreement():       # fake entity range puts the db.py site inside "other" -> disagreements == 1
def test_sem_absent_is_not_measured():                           # run raises FileNotFoundError -> measured is False
@pytest.mark.skipif(shutil.which("graphify") is None, reason="graphify not installed")
def test_live_graphify_agrees_with_bfs_runner_on_the_fixture(tmp_path): ...   # same "calls" and "raw" blocks with the real build and runner
```

Run: `uv run pytest tests/test_exposure_gate.py -q`. Expected: FAIL, then PASS (the live test must run, not skip, on the executor's machine).

- [ ] **Step 9: Run the gate on both repositories.**

Run: `uv run tests/exposure_gate.py fixture --out "$TMPDIR/exposure-gate-fixture.json" --sem` and `uv run tests/exposure_gate.py run --root . --input tests/fixtures/exposure/gate_skills.json --out "$TMPDIR/exposure-gate-skills.json" --sem`
Expected: each prints its five threshold lines and `PASS` or `FAIL`. Confirm `git status --short` shows no `graphify-out/` in the repo.

- [ ] **Step 10: Decide sem.** sem is adopted (as an optional tool) only if `disagreements / sites > 0.05` on either repository. The pilot predicts 0. If adopted, record it and stop after this task (Design changes, item 9).

- [ ] **Step 11: Run the five CI checks.** Expected: all pass.

- [ ] **Step 12: Write the result and commit.** `docs/superpowers/decisions/<run date>-journey-exposure-feasibility.md` with: graphify and sem versions; one table per repository with the five measured values beside their thresholds and the pilot row; the raw-graph row (evidence for Design Change 1); seconds per query; the sem numbers and decision; every pair whose result differs from its label; the verdict.

```bash
git add discover/scripts/exposurelib tests/exposure_fixture.py tests/exposure_gate.py tests/fixtures/exposure tests/test_exposure_*.py pyproject.toml docs/superpowers/decisions
git commit -m "feat(discover): journey exposure feasibility gate (#54)"
```

- [ ] **Step 13: GATE.** PASS on both repositories and sem not adopted: continue to Task 2 once Design Changes 1 to 4 are approved. Anything else: stop #54, leave the branch unmerged, and report the decision file path and the measured rates to the main session. Do not execute Tasks 2 to 9.

---

### Task 2: Exposure contract and worked example (conditional on Task 1 PASS)

**Files:**
- Create: `discover/references/contracts/exposure.schema.json`, `discover/references/contracts/examples/exposure.example.json`, `tests/test_exposure_contract.py`
- Modify: `tests/discover_origins.py` (add `EXPOSURE_SCHEMAS = ("exposure",)`), `tests/test_discover_origins.py` (`test_real_contract_dirs_match_the_origin_lists` adds `EXPOSURE_SCHEMAS`), `discover/scripts/validate.py` (add the `maxItems` keyword beside `minItems`; it has none today), `tests/test_depmodel_validate.py` (`test_max_items_rejects_a_longer_array`, `test_max_items_accepts_the_limit`)

**Interfaces (produced):** the contract, in the house style of `synthesis.schema.json` (draft 2020-12, descriptions on every field, `additionalProperties: false` on `journeys[]` items, `links[]` items and `evidence[]` items):

| Field | Type and rule |
|---|---|
| `contract_version` | string; `"1.0.0"` in the example |
| `target`, `ref` | as in `synthesis.schema.json` |
| `journey_source` | `confirmed` or `candidate` |
| `engine` | `{tool: "graphify", version: string, relations: string[]}`, all required |
| `journeys[]` | `id`, `name`, `business_criticality` (`critical|high|medium|low`), `entry_point`, `resolved_node` (null or `{id, label, location, resolved_by: heuristic|llm}`), `unresolved_reason` (string or null); all required |
| `links[]` | `journey_id`, `dependency_id`, `status` (`reachable|not_reached|unresolved`), `review` (`none|corroborated|uncorroborated`), `review_note` (string or null), `unresolved` (null or `{end: entry_point|dependency|both, reason}`), `evidence[]`, `covered_by` (array, `maxItems: 0`, described as reserved for a later producer); all required |
| `links[].evidence[]` | `site` (`file:line`), `node_id` (string or null), `outcome` (`path|no_path|unresolved`), `path` (null or `{hops: integer, text: string, confidence: string or null}`), `structural_hint` (string or null: the raw-graph path text when the call-only graph has none) |
| `assumptions[]` | `{claim, why_unconfirmed}` |
| `statistics` | `journeys: {total, resolved, unresolved}`, `sites: {total, resolved, unresolved, skipped_non_code}`, `links: {total, reachable, not_reached, unresolved}`; all integers, all required |

Required at the top level: everything except `ref`. The schema description states that `not_reached` is never proof of non-exposure and that consumers must treat `not_reached` and `unresolved` as possibly exposed.

The example uses the ids of `synthesis.example.json` and `journeys.example.json` (`J1`, `J2`, `service:postgres-primary`) and shows one link of each status, one `corroborated` and one `uncorroborated` review, and a `structural_hint`.

- [ ] **Step 1: Write failing tests** (`tests/test_exposure_contract.py`, using `tests/schema_check.py`):

```python
def test_example_validates():                    assert validate(EXAMPLE, SCHEMA, base_dir=CONTRACTS) == []
def test_enums_are_pinned():                     # status, review, journey_source, outcome, unresolved.end, resolved_by: exact lists
def test_covered_by_must_be_empty():             # example with covered_by ["t"] on one link -> errors non-empty
def test_unknown_link_status_is_rejected():      # "maybe" -> errors non-empty
def test_statistics_agree_with_the_example():    # links.total == len(links) == reachable + not_reached + unresolved
def test_example_shows_every_status_and_review():
def test_validate_cli_accepts_the_example():     # subprocess: discover/scripts/validate.py exposure <example> -> exit 0
```

- [ ] **Step 2: Run.** `uv run pytest tests/test_exposure_contract.py tests/test_discover_origins.py -q`. Expected: FAIL (schema file missing).
- [ ] **Step 3: Add `maxItems` to `validate.py` with its two tests; write the schema and example; update the two origin files.**
- [ ] **Step 4: Run** `uv run pytest tests/test_exposure_contract.py tests/test_discover_origins.py tests/test_depmodel_validate.py -q`. Expected: PASS.
- [ ] **Step 5: Run the five CI checks; commit** `feat(discover): exposure contract and example (#54)`.

---

### Task 3: Journey and dependency-site inputs (conditional on Task 1 PASS)

**Files:**
- Create: `discover/scripts/exposurelib/journeys.py`, `discover/scripts/exposurelib/sites.py`, `tests/test_exposure_inputs.py`
- Modify: `tests/exposure_fixture.py` (add `fixture_journeys()`, `fixture_journeys_md()`, `fixture_synthesis()`)

**Interfaces:**
- Consumes: nothing from Task 1 at runtime.
- Produces:

```python
# journeys.py
class JourneyInputError(ValueError): ...
def load_journeys(root: Path, candidates_path: Path | None) -> tuple[str, list[dict]]
#   -> ("confirmed" | "candidate", [{"id", "name", "business_criticality", "entry_point", "evidence": [...]}]), ordered by id
# sites.py
class SynthesisInputError(ValueError): ...
def dependency_sites(synthesis: dict) -> list[dict]
#   -> [{"id": "<category>:<slug>", "sites": ["file:line", ...]}], ordered by id; sites deduplicated, order kept
```

`load_journeys`: when `<root>/docs/journeys.md` exists it is the only source: take the last fenced json block, require an object with a `candidates` list whose entries have string `id`, `name`, `entry_point` and a valid `business_criticality`; any failure raises `JourneyInputError` naming the file. Otherwise `candidates_path` is required and read the same way. Duplicate ids raise. `evidence` defaults to `[]` (user-supplied journeys carry none).

`dependency_sites` follows Design Change 3. Evidence strings are passed through unfiltered (code or not); `CodeGraph.site_node` classifies them later. A `service` category whose `status` is `failed` raises `SynthesisInputError`: an empty list from a failed scan must not become "no dependencies".

`fixture_synthesis()` returns a document that validates against `synthesis.schema.json`: services `postgres` (evidence compose line and `app/db.py` site), `redis` (`evidence: []`; the `app/cache.py` site only in `details.used_by[0].evidence`), `stripe-api`, `statsd`, `smtp` (compose evidence only), a `build`-lifecycle service `service:ci-cache`, `package:libpq-16` with a `native-library` loading site at the `app/db.py` site, `package:requests-2.32.0` with bare-path evidence and no loading site, `component:api`, and `health[]` entries for `component:api` (an `upstream_health` condition on `service:postgres`, a `presence` condition on `package:libpq-16`) and for `service:postgres` (a `bound` condition on itself, a `presence` condition on `network:postgres-5432`). Every condition's `required_for` is `["component:api"]`, and `graph.nodes` lists every id named here. `fixture_journeys()` holds J1 to J6 from Task 1 in the journeys contract shape; `fixture_journeys_md()` wraps it as `docs/journeys.md` text ending in the fenced json block.

- [ ] **Step 1: Write failing tests:**

```python
def test_confirmed_set_wins_over_candidates(tmp_path):      # journeys.md present and candidates_path given -> source "confirmed"
def test_candidates_used_when_no_journeys_md(tmp_path):     # source "candidate", ids J1..J6
def test_last_json_block_is_used(tmp_path):                 # an earlier ```json block in the doc is ignored
def test_malformed_block_fails_and_does_not_fall_back(tmp_path):   # broken json + valid candidates_path -> JourneyInputError mentioning "docs/journeys.md"
def test_journeys_md_without_a_json_block_fails(tmp_path):
def test_neither_source_fails(tmp_path):
def test_user_supplied_journey_has_empty_evidence(tmp_path):
def test_duplicate_ids_fail(tmp_path):
def test_fixture_synthesis_is_a_valid_synthesis_contract():
def test_universe_is_run_services_and_packages_with_loading_sites():
    assert [d["id"] for d in dependency_sites(fixture_synthesis())] == [
        "package:libpq-16", "service:postgres", "service:redis", "service:smtp", "service:statsd", "service:stripe-api"]
def test_used_by_evidence_is_a_site_and_duplicates_collapse():
def test_failed_service_category_raises():
```

- [ ] **Step 2: Run.** `uv run pytest tests/test_exposure_inputs.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement both modules and the three fixture builders.**
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Run the five CI checks; commit** `feat(discover): exposure journey and site inputs (#54)`.

---

### Task 4: `exposure.py resolve` and the resolution file (conditional on Task 1 PASS)

**Files:**
- Create: `discover/scripts/exposure.py`, `discover/scripts/exposurelib/jsonio.py`, `tests/test_exposure_resolve.py`

**Interfaces:**
- Consumes: `build_graph`, `graphify_version`, `load_graph`, `write_calls_graph`, `CALL_RELATIONS`, `resolve_entry`, `load_journeys`, `dependency_sites`; test doubles `fake_build`, `bfs_runner`.
- Produces:

```python
# jsonio.py
def read_json(path: Path) -> object                       # ValueError naming the path on unreadable or invalid JSON
def write_json_atomic(path: Path, document: object) -> None   # temp file in the same dir + os.replace; indent 2, sort_keys, trailing newline
# exposure.py
def main(argv=None, *, build=build_graph, runner=graphify_path, version=graphify_version) -> int
```

CLI: `exposure.py resolve --root SCAN_ROOT --synthesis SYNTHESIS.json --run-dir RUN_DIR [--journeys JOURNEYS.json] [--force]`. It builds the graph into `RUN_DIR/graphify-out`, writes `RUN_DIR/graph.calls.json`, and writes `RUN_DIR/exposure.resolution.json`, printing that path:

```json
{"resolution_version": 1, "target": "...", "ref": null, "journey_source": "candidate",
 "engine": {"tool": "graphify", "version": "0.9.123", "relations": ["calls", "..."]},
 "graph": "<RUN_DIR>/graphify-out/graph.json", "calls_graph": "<RUN_DIR>/graph.calls.json",
 "journeys": [{"id": "J1", "name": "...", "business_criticality": "critical", "entry_point": "POST /orders", "evidence": [],
               "node_id": "app_routes_create_order", "resolved_by": "heuristic", "reason": null,
               "candidates": [{"node_id": "...", "label": "...", "location": "file:line"}]}],
 "dependencies": [{"id": "service:postgres", "sites": [{"site": "app/db.py:7", "node_id": "app_db_connect", "resolved_by": "edge", "reason": null}]}]}
```

`target` and `ref` are copied from the synthesis document. State: every run rebuilds the graph. If the resolution file already exists the command exits 2 naming it unless `--force` is given, because the file may hold LLM edits. Overlapping runs in one run dir are not supported; the atomic write keeps the file whole.

- [ ] **Step 1: Write failing tests** (call `exposure.main([...], build=fake_build, runner=bfs_runner, version=lambda: "0.9.123")` in process; error paths also once through `subprocess` like `tests/test_idmap_cli.py`):

```python
def test_resolve_writes_the_resolution_file(run_dir, repo):
    doc = json.loads((run_dir / "exposure.resolution.json").read_text())
    assert [j["node_id"] is not None for j in doc["journeys"]] == [True, True, True, True, True, False]
    assert doc["journeys"][5]["reason"] == "no_match"
    assert site(doc, "service:postgres", "docker-compose.yml")["reason"] == "not_code"
    assert doc["journey_source"] == "candidate" and doc["engine"]["relations"] == list(CALL_RELATIONS)
def test_confirmed_source_when_journeys_md_exists(run_dir, repo):
def test_nothing_is_written_under_the_scan_root(run_dir, repo):        # recursive listing of repo is unchanged
def test_existing_resolution_is_not_overwritten_without_force(run_dir, repo):   # exit 2, file bytes unchanged; --force replaces it
def test_missing_graphify_exits_2_with_install_hint(run_dir, repo):    # build raises GraphBuildError
def test_unreadable_synthesis_exits_2_naming_the_path(run_dir, repo):
def test_usage_error_is_json_on_stderr():                              # subprocess, no args -> exit 2, stderr parses as {"error": ...}
```

- [ ] **Step 2: Run.** `uv run pytest tests/test_exposure_resolve.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `jsonio.py` and the `resolve` subcommand** (argparse subparsers on `JsonErrorParser`).
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Run the five CI checks; commit** `feat(discover): exposure resolve stage (#54)`.

---

### Task 5: `exposure.py link` and `review` (conditional on Task 1 PASS)

**Files:**
- Create: `discover/scripts/exposurelib/contract.py`, `tests/test_exposure_link.py`
- Modify: `discover/scripts/exposure.py`

**Interfaces:**
- Consumes: the resolution file (Task 4), `PathResult`, `load_graph`, `write_json_atomic`, the schema (Task 2).
- Produces:

```python
class ResolutionError(ValueError): ...
class ReviewError(ValueError): ...
BOUNDARY_CLAIM = "A journey that reaches a dependency only through another component over the network is reported not_reached."
def build_contract(resolution: dict, graph: CodeGraph, runner) -> dict     # a document valid against exposure.schema.json; every review "none"
def apply_review(contract: dict, review: dict) -> dict                    # new document; statuses unchanged; assumptions rebuilt
```

CLI: `exposure.py link RESOLUTION.json [--out EXPOSURE.json]` (default `exposure.json` beside the resolution file) and `exposure.py review EXPOSURE.json REVIEW.json` (rewrites `EXPOSURE.json` atomically). Review file: `{"reviews": [{"journey_id", "dependency_id", "review": "corroborated" | "uncorroborated", "note": "<what was read, with file:line>"}]}`.

Rules:
- `build_contract` first validates the resolution: every non-null `node_id` exists in the graph; `resolved_by` is `heuristic`, `llm`, `edge`, `enclosing` or null; a null `node_id` has a `reason`. All offenders are named in one `ResolutionError`.
- One link per (journey, dependency), ordered by journey id then dependency id. Journey node null: `unresolved`, `end: "entry_point"` (or `"both"` when the dependency has no resolved site), no evidence queries. Dependency with no resolved site: `unresolved`, `end: "dependency"`, reason `no_code_site`. Otherwise query each distinct resolved site node on the call-only graph: any `path` makes the link `reachable`; else any `no_path` makes it `not_reached`; else (`ambiguous` or `no_node` only) `unresolved` with reason `graph_lookup_failed`. Evidence keeps one entry per site tried, skipped sites included with `outcome: "unresolved"`.
- For each `no_path` evidence entry, query the raw graph; a `path` there is stored as `structural_hint`.
- `statistics.sites` counts (dependency, site) pairs: reason `not_code` or `malformed` is `skipped_non_code`, `file_not_in_graph` is `unresolved`, anything with a node is `resolved`.
- Queries are cached per (source, target, graph). A `PathQueryError` aborts the run with exit 2.
- `assumptions[]`: always `BOUNDARY_CLAIM`; when `journey_source` is `candidate`, one stating the journeys are unconfirmed candidates; and per journey with a `not_reached` link whose review is not `corroborated`, one naming the journey and those dependency ids, with `why_unconfirmed` naming dynamic dispatch, dependency injection, framework routing and module-level clients.
- `apply_review` rejects (one `ReviewError` naming all): a pair that is not a link, a link whose status is not `not_reached`, a review value outside the two allowed, a duplicate pair.
- State: `link` is deterministic and overwrites its output, which resets reviews to `none`; `review` is idempotent.

- [ ] **Step 1: Write failing tests** (fixture resolution produced by Task 4's `resolve` with `fake_build`; runner `bfs_runner`):

```python
def test_fixture_contract_validates_and_counts():
    assert validate(c, SCHEMA, base_dir=CONTRACTS) == []
    assert c["statistics"]["links"] == {"total": 36, "reachable": 9, "not_reached": 16, "unresolved": 11}
    assert c["statistics"]["sites"] == {"total": 7, "resolved": 5, "unresolved": 0, "skipped_non_code": 2}
def test_statuses():
    assert status(c, "J1", "service:redis") == "reachable" and status(c, "J2", "service:redis") == "not_reached"
    assert status(c, "J3", "service:postgres") == "not_reached"          # same file as J1's handler
    assert status(c, "J1", "service:stripe-api") == "not_reached"        # dynamic import
def test_reachable_evidence_carries_the_path_text():                     # path.hops >= 1, "-->" in path.text
def test_structural_hint_only_where_the_raw_graph_connects():
    assert hint(c, "J3", "service:postgres") and hint(c, "J1", "service:statsd") and hint(c, "J1", "service:stripe-api") is None
def test_unresolved_journey_has_only_unresolved_links():                 # J6: six links, end "entry_point" or "both"
def test_dependency_without_code_site_is_unresolved_not_not_reached():   # service:smtp, end "dependency", reason "no_code_site"
def test_covered_by_is_always_empty():
def test_exit_3_from_the_runner_makes_the_link_unresolved():             # runner returning "ambiguous" for one dependency's only site
def test_unknown_node_id_in_resolution_exits_2_naming_it():              # also resolved_by "guess"
def test_llm_resolved_entry_is_accepted_and_recorded():                  # J6 node_id set, resolved_by "llm" -> resolved_node.resolved_by == "llm"
def test_assumptions_list_unreviewed_not_reached_per_journey():
def test_corroborated_review_removes_the_dependency_from_assumptions():  # status still not_reached
def test_uncorroborated_review_keeps_it_and_stores_the_note():
def test_review_of_a_reachable_or_unknown_link_is_rejected():
def test_review_twice_is_byte_identical():
```

- [ ] **Step 2: Run.** `uv run pytest tests/test_exposure_link.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `contract.py` and the two subcommands.**
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Run the five CI checks; commit** `feat(discover): exposure link and review stages (#54)`.

---

### Task 6: `synthesis.exposure.json` writer and the `required_for` description (conditional on Task 1 PASS)

**Files:**
- Create: `discover/scripts/exposurelib/enrich.py`, `tests/test_exposure_enrich.py`
- Modify: `discover/scripts/exposure.py`, `discover/references/contracts/synthesis.schema.json` (the `required_for` description only)

**Interfaces:**
- Consumes: an exposure contract (Task 5), `fixture_synthesis()`, `write_json_atomic`.
- Produces: `class EnrichError(ValueError)`; `def enrich(synthesis: dict, exposure: dict) -> dict` (a deep copy; inputs untouched). CLI: `exposure.py enrich EXPOSURE.json SYNTHESIS.json` writes `synthesis.exposure.json` in SYNTHESIS.json's directory and prints its path.

Rules: Design Change 4. Journey ids are appended after the existing ids, sorted, without duplicates; nothing is ever removed. `EnrichError` when the two documents' `target` differ, when their `ref` commits differ (absent equals null), or when a `reachable` link names a dependency id that is no `graph.nodes[].id` in the synthesis document. The CLI exits 2 when the input file is itself named `synthesis.exposure.json`.

New `required_for` description (replace the existing text; no version field changes anywhere):

> Ids of the components ('component:<slug>', from components[]), functions, or journeys ('journey:<id>', a discover:journeys id) that need this condition met, from static evidence. `synthesize` writes components and functions; journey ids are added only by `discover:exposure`, only for links it found reachable, and only in its `synthesis.exposure.json` copy. Records which callers depend on it, never how important any of them are; may be empty when no caller could be established.

- [ ] **Step 1: Write failing tests:**

```python
def test_reachable_journeys_land_on_service_entry_and_subject_conditions():
    out = enrich(fixture_synthesis(), contract)
    assert required(out, "service:postgres", subject="network:postgres-5432") == ["component:api", "journey:J1", "journey:J2", "journey:J4", "journey:J5"]
    assert "journey:J1" in required(out, "component:api", subject="service:postgres")
    assert "journey:J1" in required(out, "component:api", subject="package:libpq-16")
def test_not_reached_and_unresolved_links_add_nothing():      # no "journey:J3", no "journey:J6" anywhere
def test_existing_ids_are_kept_first_and_nothing_is_removed():
def test_inputs_are_not_mutated():                            # deep-equal to fresh fixtures afterwards
def test_output_is_a_valid_synthesis_contract():
def test_cli_writes_beside_the_synthesis_file_and_leaves_it_byte_identical(tmp_path):   # sha256 before == after
def test_second_run_is_byte_identical(tmp_path):
def test_target_or_ref_mismatch_exits_2_and_writes_nothing(tmp_path):
def test_unknown_dependency_id_is_named(tmp_path):
def test_refuses_an_already_enriched_input_name(tmp_path):
def test_required_for_description_admits_journey_ids():       # "journey:<id>" and "synthesis.exposure.json" in the schema description
def test_synthesis_example_still_validates():
```

- [ ] **Step 2: Run.** `uv run pytest tests/test_exposure_enrich.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `enrich.py`, the subcommand, and the description edit.**
- [ ] **Step 4: Run again, plus** `uv run pytest tests/test_dependency_model_contracts.py -q`. Expected: PASS.
- [ ] **Step 5: Run the five CI checks; commit** `feat(discover): write journey ids into a synthesis copy (#54)`.

---

### Task 7: HTML report (conditional on Task 1 PASS)

**Files:**
- Create: `discover/scripts/reportlib/page.py`, `discover/scripts/reportlib/output.py`, `discover/scripts/reportlib/exposure.py`, `discover/scripts/exposure_report.py`, `tests/test_exposure_report.py`
- Modify: `discover/scripts/reportlib/render.py` (`render_report` builds its shell through `html_page`; `_e` and `_details` become imports), `discover/scripts/profile_report.py` (imports `write_report` and `resolve_destination as _destination` from `reportlib.output`)

**Interfaces:**
- Produces:

```python
# reportlib/page.py
def escape(value: object) -> str
def details(summary: str, body: str, identifier: str | None = None) -> str
def html_page(*, title: str, eyebrow: str, intro: Sequence[str], sections: Sequence[tuple[str, str, str]], footer: str) -> str
#   sections are (key, heading, body_html); emits the doctype, CSP (STYLE and SCRIPT hashes), skip link, header, nav, main and footer that render_report emits today
# reportlib/output.py
def resolve_destination(output: Path, input_paths: list[Path]) -> Path
def write_report(output: Path, html: str, input_paths: list[Path]) -> None
# reportlib/exposure.py
def render_exposure(contract: dict, title: str | None = None) -> str
```

CLI: `exposure_report.py EXPOSURE.json [--out FILE.html] [--title TEXT] [--open]`, default output `exposure.html` beside the contract, same exit and browser behavior as `profile_report.py`. The contract is validated against `exposure.schema.json` (`validate.py`'s `resolve_refs` and `validate`) before rendering; invalid exits 2 and writes nothing.

Layout: a banner naming the journey source (`confirmed`: "Journeys were confirmed by a person (docs/journeys.md)"; `candidate`: "Journeys are unconfirmed candidates from discover:journeys; treat every link as provisional"); a summary of `statistics`; one section per journey ordered by `business_criticality` then id, with a table of its links (dependency, status, review) and each link's evidence inside a `<details>` element (site, node, path text, structural hint, review note); unresolved journeys with their reason; assumptions; and a fixed sentence that `not_reached` is not proof and `unresolved` means an end could not be found in the code graph.

- [ ] **Step 1: Pin the existing report.** Add to `tests/test_profile_html_report.py` a test `test_profile_report_bytes_are_unchanged_by_the_page_extraction` asserting the sha256 of `render_report` over the bundled example contracts; compute the literal from the code as it stands before any edit. Run: `uv run pytest tests/test_profile_html_report.py -q`. Expected: PASS.
- [ ] **Step 2: Extract `page.py` and `output.py`.** Run: `uv run pytest tests/test_profile_html_report.py tests/test_profile_html_cli.py tests/test_profile_html_inputs.py -q`. Expected: PASS, the pinned hash included.
- [ ] **Step 3: Write failing exposure report tests:**

```python
def test_candidate_banner():        assert "unconfirmed candidates" in render_exposure(candidate_contract)
def test_confirmed_banner():        assert "confirmed by a person" in render_exposure(confirmed_contract)
def test_every_link_is_rendered_with_its_status_and_review():
def test_path_evidence_sits_in_a_details_element():
def test_not_reached_is_stated_as_not_proof():
def test_contract_text_is_escaped():                  # journey name "<script>alert(1)</script>" never appears unescaped
def test_page_uses_the_shared_shell():                # same CSP meta and STYLE as render_report
def test_default_output_is_beside_the_contract(tmp_path):
def test_invalid_contract_exits_2_and_writes_nothing(tmp_path):
def test_output_colliding_with_the_input_is_refused(tmp_path):
def test_the_worked_example_renders():
```

- [ ] **Step 4: Run.** `uv run pytest tests/test_exposure_report.py -q`. Expected: FAIL.
- [ ] **Step 5: Implement `reportlib/exposure.py` and `exposure_report.py`.** Run again. Expected: PASS.
- [ ] **Step 6: Run the five CI checks; commit** `feat(discover): exposure HTML report (#54)`.

---

### Task 8: Skill, requirements and derived artifacts (conditional on Task 1 PASS)

**Files:**
- Create: `discover/skills/exposure/SKILL.md`, `tests/test_exposure_coupling.py`
- Modify: `discover/requirements.json`, `scripts/verify-marketplace.sh`, `README.md`, `docs/ARCHITECTURE.md`, `tests/discover_origins.py`, `tests/test_discover_origins.py`, `tests/test_dependency_model_coupling.py` (the pinned skill-list string in `test_verify_script_declares_the_plugin_with_its_full_skill_list`), and whatever `uv run scripts/gen_codex_manifests.py` regenerates
- Do not modify: any `plugin.json` version, `marketplace.json`, any `contract_version`

**Interfaces:**
- Consumes: the CLIs of Tasks 4 to 7 and `validate.py`.
- Produces: `/discover:exposure [path] [--ref <branch>] [--out <file.html>]`.

SKILL.md (frontmatter `name: exposure` and `description` only: no `version`, no `disable-model-invocation`; the description states read-only, what it emits, and when to use it; the body dispatches no subagents, so `tests/test_plugin_structure.py` asks for no fallback note). Procedure, in this order:
1. Preflight: `graphify --version`; when absent, stop with the install command from `requirements.json`.
2. Obtain the synthesis contract: use the one handed over, or invoke `discover:synthesize` by name with the same `--ref`; save it as `<run_dir>/synthesis.json`. The run dir is the one `depscan.py <path> [--ref <ref>] --write` prints (the directory `synthesize` saved its envelopes in; the command is the one `dependency-report` documents for recovering it). The scan root is the target path, or the run dir's snapshot for `--ref`.
3. Journeys: when `<scan_root>/docs/journeys.md` exists the script reads it; otherwise invoke `discover:journeys` by name and save its contract as `<run_dir>/journeys.json`.
4. `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/exposure.py resolve --root <scan_root> --synthesis <run_dir>/synthesis.json --run-dir <run_dir> [--journeys <run_dir>/journeys.json]`.
5. LLM resolution: for each journey or site with a null `node_id`, read its `candidates`, run `graphify explain "<node id>" --graph <graph>` and read the cited code, then set `node_id` (an id that exists in the graph) and `resolved_by: "llm"`, or leave it null with a `reason`. Never guess; never point an entry at a function that registers many handlers.
6. `exposure.py link <run_dir>/exposure.resolution.json`.
7. LLM review of `not_reached` links, those with a `structural_hint` first, then by `business_criticality`: read the code from the entry point; write `<run_dir>/exposure.review.json` with `corroborated` or `uncorroborated` and a note citing `file:line`. Unreviewed links stay `none`.
8. `exposure.py review <run_dir>/exposure.json <run_dir>/exposure.review.json`.
9. `exposure.py enrich <run_dir>/exposure.json <run_dir>/synthesis.json`.
10. Validate: `validate.py exposure <run_dir>/exposure.json` and `validate.py synthesis <run_dir>/synthesis.exposure.json`.
11. `exposure_report.py <run_dir>/exposure.json [--out <file.html>]`.
12. Emit the exposure contract, then a short summary: journey source, the three link counts, unresolved journeys, review counts, the three output paths.

Rules section: read-only (the graph is built in the run dir; nothing is written into the target); `not_reached` is never proof and is never rewritten to `reachable` by a review; cross-service paths are not followed; no criticality judgment beyond carrying `business_criticality`; invoke `discover:synthesize` and `discover:journeys` by name, never by path; record no secret values.

`requirements.json` gains: `{"name": "graphify", "required": true, "why": "exposure builds the code graph and answers every journey-to-dependency path query with graphify; there is no fallback engine", "probe": ["graphify", "--version"], "version_pattern": "graphify (\\d+\\.\\d+\\.\\d+)", "min_version": "0.9.123", "install": {"macos": "uv tool install graphifyy", "docs": "https://docs.graphify.com"}}`. `sem` is not added (Task 1, Step 10).

Derived artifacts:
- `tests/discover_origins.py`: `EXPOSURE_SKILLS = ("exposure",)`; `tests/test_discover_origins.py::test_real_skill_dir_matches_the_origin_lists` includes it. `exposure` is deliberately not in `DEPENDENCY_SKILLS`, whose phrase checks do not fit it.
- `scripts/verify-marketplace.sh`: the `discover` entry becomes `"discover:development:config,dependency-model,dependency-report,docs,exposure,journeys,network,package,platform,project-profile,project-report,security,service,stack,synthesize,topology"`; `SCRIPTS` gains `discover/scripts/exposure.py` and `discover/scripts/exposure_report.py`. Update the pinned string in `tests/test_dependency_model_coupling.py` to match.
- `uv run scripts/gen_codex_manifests.py`, and commit its output.
- `README.md`: a `- **exposure** — ...` bullet after `dependency-report` in `### discover`, and "`exposure` also requires `graphify`" in the paragraph that names `syft`. The plugin count sentence is unchanged.
- `docs/ARCHITECTURE.md`: node `x_expo["exposure"]` in the `discover` subgraph; edges `x_synth -- "synthesis" --> x_expo`, `p_journeys -- "journeys" --> x_expo`, `i_design -. "docs/journeys.md" .-> x_expo`; a catalog row (emits the `exposure` contract, `synthesis.exposure.json` and `exposure.html` in the run dir; consumes `synthesis`, `journeys` or `docs/journeys.md`, graphify); one prose sentence that journey ids in `required_for` come only from `exposure` and only in its copy; an entry-point row "Find which journeys reach which dependencies | `/discover:exposure`". Keep the phrases `used_by` and `ids.json` that `test_architecture_states_who_fills_required_for` asserts.

- [ ] **Step 1: Write failing tests** (`tests/test_exposure_coupling.py`, with `collapse_ws` as in `tests/test_dependency_model_coupling.py`):

```python
def test_skill_names_its_contract_example_and_scripts():      # exposure.schema.json, examples/exposure.example.json, scripts/exposure.py, scripts/exposure_report.py
def test_skill_invokes_synthesize_and_journeys_by_name():     # "discover:synthesize", "discover:journeys"; no "scripts/depgraph.py", no "profile_inventory.py"
def test_skill_states_read_only_and_not_proof():
def test_skill_reads_the_confirmed_journeys_doc():            # "docs/journeys.md"
def test_skill_runs_the_four_stages_in_order():               # first index of "exposure.py resolve" < "exposure.py link" < "exposure.py review" < "exposure.py enrich"
def test_skill_never_tells_graphify_to_write_into_the_target():   # "graphify update" does not appear in SKILL.md
def test_requirements_declare_graphify_required_with_argv_probe():
def test_verify_script_lists_exposure_and_both_scripts():
def test_readme_and_architecture_document_exposure():         # "**exposure**" in README; "x_expo" and "synthesis.exposure.json" in ARCHITECTURE
```

- [ ] **Step 2: Run.** `uv run pytest tests/test_exposure_coupling.py -q`. Expected: FAIL.
- [ ] **Step 3: Write SKILL.md, edit `requirements.json`, and make every derived-artifact edit above.**
- [ ] **Step 4: Regenerate and re-render.** Run `uv run scripts/gen_codex_manifests.py`. Extract the Mermaid block of `docs/ARCHITECTURE.md` to `$TMPDIR/arch.mmd` and run `npx -y -p @mermaid-js/mermaid-cli mmdc -i "$TMPDIR/arch.mmd" -o "$TMPDIR/arch.svg"` (prefix with `export NVM_DIR=~/.nvm; . "$NVM_DIR/nvm.sh"`). Expected: an SVG is written with no parse error.
- [ ] **Step 5: Run.** `uv run pytest tests/test_exposure_coupling.py tests/test_discover_origins.py tests/test_dependency_model_coupling.py tests/test_plugin_structure.py tests/test_env_declarations.py tests/test_codex_manifests.py -q`. Expected: PASS.
- [ ] **Step 6: Run the five CI checks; commit** (one commit holding the skill and every derived artifact) `feat(discover): exposure skill and derived artifacts (#54)`.

---

### Task 9: Final verification (conditional on Task 1 PASS)

**Files:** none created. A fix found here goes back to the task that owns the code, with a regression test.

- [ ] **Step 1: Live end-to-end on the fixture** (real graphify, no test doubles). Write `$TMPDIR/exposure-e2e.sh` (`set -euo pipefail`, absolute paths, passes `shellcheck`): materialize the fixture repo and `fixture_synthesis()` and `fixture_journeys()` into a temp dir with a one-line `uv run python -c` importing `tests/exposure_fixture.py`; run `resolve`, `link`, `enrich`, both `validate.py` calls, and `exposure_report.py`; print the `statistics.links` object and the three output paths.

Run: `bash "$TMPDIR/exposure-e2e.sh"`
Expected: `{"total": 36, "reachable": 9, "not_reached": 16, "unresolved": 11}`; both validations exit 0; the fixture repo directory listing is unchanged; `exposure.html` exists.

- [ ] **Step 2: Re-run the gate** (`uv run tests/exposure_gate.py fixture ...` and `run --root . ...`). Expected: PASS on both, same numbers as the decision file.

- [ ] **Step 3: Run the five CI checks and show each result.**

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run scripts/gen_codex_manifests.py --check
bash scripts/verify-marketplace.sh
```

Expected: all five exit 0. Confirm `git status --short` is clean and that no `graphify-out/` exists in the repo.

- [ ] **Step 4: Confirm no version moved.** Run `git diff main -- '*/.claude-plugin/plugin.json' .claude-plugin/marketplace.json` and `git diff main -- discover/references/contracts | rg -n 'contract_version' -`.
Expected: the first shows no changed `version` line; the second prints only the added line of the new `exposure.example.json`.

- [ ] **Step 5: Report and stop.** Report the branch name, the commit list, the five results, the gate numbers, and the open follow-ups (file one GitHub issue per follow-up; #50 and #51 consume `exposure.json` and `synthesis.exposure.json` from the run dir). Do not merge, push, bump a version, or invoke `superpowers:finishing-a-development-branch`.

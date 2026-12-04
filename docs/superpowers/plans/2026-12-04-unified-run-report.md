# Unified Run Report Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One offline HTML page per run that ties every discovery and planning output together, rendered by a new `report` plugin and invoked at the end of each run-ending skill (#144).

**Architecture:** A new `report` plugin holds one script, `report/scripts/project_report.py`, and one package, `report/scripts/runreport/`. The package loads explicitly handed files (`--input <file> --schema <schema>`), builds an id index across contracts, checks an optional model-written summaries file against that index, and renders ten static HTML sections with raw data behind closed `<details>` elements. `discover:project-report` and `discover:project-profile` are retired; `report:project` and `report:profile` replace them, and three run-ending skills gain an optional hook.

**Tech Stack:** Python 3.11+, `uv run --script` (PyYAML declared in the script header), pytest, ruff. No other dependency.

**Spec:** `docs/superpowers/specs/2026-12-04-unified-run-report-design.md` (approved, frozen). Read it with this plan.

## Global Constraints

Every task's requirements include this section. A task's implementer sees only that task and this section.

**Repo rules**

- Run everything with `uv run`; never call `python`, `pytest` or `ruff` directly. ruff is the only linter and formatter. Tests live in the flat `tests/` directory. American English everywhere.
- Before every commit run `uv run ruff check .` and `uv run ruff format --check .` plus the task's own test command, all passing. A task that edits any `SKILL.md`, `README.md`, `docs/ARCHITECTURE.md`, `plugin.json`, `marketplace.json` or `scripts/verify-marketplace.sh` also runs `uv run pytest -q`, `uv run scripts/gen_codex_manifests.py --check` and `bash scripts/verify-marketplace.sh` before committing, because many tests pin skill and doc text.
- Stage only the files the task names. End each commit message with the attribution lines your session's instructions give. Never open a pull request.
- Plugins never import each other's scripts and never read another plugin's directory by a hard-coded path. Tests may read any file in the repo.
- Names a task "consumes" are already in the repo at the path its Consumes line gives: read the signatures there.
- Mermaid check, for any task that edits the graph in `docs/ARCHITECTURE.md`: copy the fenced `mermaid` block to a scratch `.mmd` file outside the repo and run `export NVM_DIR=~/.nvm; . "$NVM_DIR/nvm.sh"; npx -y -p @mermaid-js/mermaid-cli mmdc -i <file.mmd> -o <file.svg>`. It must exit 0.
- Nothing in the `report` plugin runs discovery, reads the target repository's source, or searches for inputs.

**Decisions made after the spec (approved by Eric)**

- Version moves in this branch, and no others: new `report` plugin `0.1.0`; `discover` `1.3.0` to `2.0.0` (removes `project-report` and `project-profile`); `test-integration` `1.3.0` to `1.4.0`; `test-api-workflows` `0.2.0` to `0.3.0`; test-integration scenario contract `1.0.0` to `1.1.0`. New summaries contract `1.0.0`.

**Spec gaps resolved by this plan (flagged for Eric; do not change them silently)**

1. `requirements.json` cannot list a plugin: `environment/references/requirements.schema.json` has only `tools`, `config` and `auth`, and `tests/test_env_declarations.py` rejects other keys. The optional dependency on `report` is stated in each hook's `SKILL.md` text and in `docs/ARCHITECTURE.md`; `test-integration/requirements.json` and `test-api-workflows/requirements.json` are not changed.
2. The ten-section layout has no section for the `docs` contract. It renders as a "Documentation and requirements" block inside section 5.
3. Schema hand-off: nine discover skills gain one sentence so an invoking skill can ask for the schema path. An input whose schema path was not reported is handed without one and shown as "not validated".
4. `synthesis.schema.json` has relative `$ref`s to sibling files. The validator resolves them inside the handed schema's own directory and nowhere else.
5. Workflow kind: a workflow is `failure` when any step has a `successCriteria` condition matching `\$statusCode\s*==\s*[45]\d\d`, else `happy`.
6. Workflow-to-journey link: sanitize each journey id by replacing every character outside `[A-Za-z0-9_-]` with `-`; a workflow links to the journey whose sanitized id equals its `workflowId` or is followed in it by `-` or `_`; the longest match wins.
7. An Arazzo file is also recognized by content (a YAML mapping with `arazzo` and `workflows` keys), because `arazzo_spec` in `.local/openapi/config.yaml` may name any file.
8. Discovery envelopes (the six category files) have supported versions but no file name. They are recognized by required keys as kind `discovery` and listed in section 10; the synthesis inventory carries their content.
9. When `journeys.md` is used and its block embeds `personas`, those personas are used instead of `personas.json`. Trimmed candidates come from `journeys.json` when it is also supplied.
10. `report` needs PyYAML, so `uv` is required for it and there is no `python3` fallback.
11. A recognized input that is unreadable, unparseable, schema-invalid or of an unsupported version stops the run (exit 2). Only an absent input, an unrecognized input, a missing schema and a bad summaries file degrade.
12. The dependency graph in section 6 draws components and non-package dependencies; packages are counted, and every edge is in a closed table.
13. A summaries file carries no `overview` section entry: the Overview's prose is `headline` and `lede`.
14. `findings[].kind` is a free string. The values `gap`, `drift`, `policy` and `tooling` get their own label and class; any other value renders as `other`.
15. The script requires `--out`. The default location (`run-report.html` in the run directory) is chosen by the `report:project` skill, so the script never writes beside an input by default.
16. A section whose rendering raises on malformed, unvalidated data is replaced by a short failure note and listed in section 10; the other sections still render.

**Names shared by every task**

- Package `report/scripts/runreport/` (import name `runreport`); CLI `report/scripts/project_report.py`. No other top-level module name under `report/scripts/`: `discover/scripts` is on `sys.path` in the same test process, so `reportlib`, `contractrefs`, `jsonargs` and `validate` are taken.
- Test preamble: `REPO = Path(__file__).resolve().parents[1]` then `sys.path.insert(0, str(REPO / "report" / "scripts"))`.
- Fixtures: `tests/fixtures/run_report/full/` (cross-linked set) and `tests/fixtures/run_report/summaries/`; helper module `tests/run_report_fixtures.py`.
- Default report file name `run-report.html`. Plugin category `development`.

**Input kinds** (`runreport.inputs.KINDS`, in this order)

| Kind | Recognized by file name | Validated with | Supported versions |
|---|---|---|---|
| `stack` | `stack.json` | `stack.schema.json` | `1.0.0` |
| `docs` | `docs.json` | `docs.schema.json` | `1.0.0` |
| `personas` | `personas.json` | `personas.schema.json` | `1.0.0` |
| `access-matrix` | `access-matrix.json` | `access-matrix.schema.json` | `1.0.0` |
| `journeys` | `journeys.json` | `journeys.schema.json` | `1.0.0`, `1.1.0` |
| `journeys-doc` | `journeys.md` | `journeys.schema.json`, applied to the last fenced `json` block | `1.0.0`, `1.1.0` |
| `topology` | `topology.json` | `topology.schema.json` | `1.0.0` |
| `synthesis` | `synthesis.json` | `synthesis.schema.json` | `1.0.0`, `1.1.0` |
| `synthesis-exposure` | `synthesis.exposure.json` | `synthesis.schema.json` | `1.0.0`, `1.1.0` |
| `exposure` | `exposure.json` | `exposure.schema.json` | `1.0.0` |
| `resilience` | `resilience.json` | `resilience.schema.json` | `1.0.0` |
| `scenarios` | `scenarios.json` | `scenario.schema.json` | `1.0.0`, `1.1.0` |
| `chaos-plan` | `chaos-plan.json` | `chaos-plan.schema.json` | `1.0.0` |
| `arazzo` | `arazzo.yaml`, `*.arazzo.yaml`, or content (gap 7) | structural checks only | none |
| `openapi` | the `--openapi` file, JSON or YAML | structural checks only | none |
| `discovery` | required keys only (gap 8) | `discovery.schema.json` | `1.0.0`, `1.1.0` |

A `.json` file whose name matches no row is recognized by key signature: it is the kind whose top-level `required` keys it all carries, trying kinds with more required keys first. `synthesis-exposure` is recognized by name only. A name-matched JSON document missing one of its kind's required keys is rejected, with or without a schema. Anything else is unrecognized and listed.

**Script CLI** (`report/scripts/project_report.py`)

    uv run --script project_report.py --input <file> [--schema <schema>] [--input ...]...
        [--openapi <file>] [--summaries <file>] --out <file.html> [--title <text>] [--open]
    uv run --script project_report.py --input ... [--openapi <file>] --summaries <file> --check-summaries

- `--schema` belongs to the nearest preceding `--input`. At least one `--input` is required. `--out` is required unless `--check-summaries` is given.
- Render mode: exit 0 prints `Report saved: <path>` then one `Browser: ...` line on stdout. Any usage, read, validation or write failure prints one `{"error": "..."}` JSON object on stderr and exits 2, leaving an existing output file untouched.
- `--check-summaries` writes nothing: exit 0 prints `{"summaries": "valid", "unresolved_cites": [...]}` on stdout; exit 1 prints `{"errors": ["<json path>: <message>", ...]}` on stderr; exit 2 as above.

**Anchors and cites**

- `runreport.model.anchor(kind, identifier)` returns `f"{kind}-{encoded}"`, where every character outside `[A-Za-z0-9_-]` becomes `.` + lowercase hex code point + `.` (`chaos-service.3a.postgres-primary.2f.unavailable`). Anchor kinds: `persona`, `journey`, `cluster`, `scenario`, `chaos`, `workflow`, `requirement`, `dependency`.
- A cite resolves by its prefix: `journey:` to `journeys.candidates[].id`; `persona:` to `personas.personas[].id`; `cluster:` to `journeys.clusters[].id`; `scenario:` to `scenarios.scenarios[].id`; `chaos:` to `chaos-plan.scenarios[].id`; `workflow:` to Arazzo `workflows[].workflowId`; `requirement:` to `docs.requirements[].id`. Any other cite is taken whole as a synthesis id (`graph.nodes[].id`, `components[].id`, `inventory.categories.*.dependencies[].id`), anchor kind `dependency`. A cite into a contract that was not supplied does not resolve.

**Page**

- Section keys and headings, in order: `overview` "Overview" (the top band), `personas` "Personas and access", `journeys` "Journeys", `gaps` "Gaps and disagreements", `stack` "Stack and topology", `dependencies` "Dependencies and health", `exposure` "Exposure and resilience", `plans` "Test plans", `arazzo` "Arazzo workflows", `not-covered` "Not covered and not run". Every section always renders; a section whose inputs are absent says "Not run" and names the missing output.
- All content is rendered in Python. The inline script only manages open drawers; the page is complete with JavaScript off.
- The page keeps a hash-pinned Content-Security-Policy (`default-src 'none'`, `style-src` and `script-src` by SHA-256, `img-src 'none'`). No `style="..."` attribute anywhere: colors come from classes (`c0` to `c7` for clusters, cycling). No `http://` or `https://` in any `src` or `href`; no `<link>`, `<img>` or external font. System font stack.
- Each of the nine sections after the top band opens with `<p class="summary" data-source="summary">` (accepted model prose) or `data-source="template"` (templated sentence). The top band's headline and lede are the Overview's prose; `<p class="lede">` carries the same `data-source` attribute.
- Raw data is a closed `<details class="raw">` built by `RawData.control(...)`; nothing else on the page shows contract JSON.

## Review Focus

1. A contract string holding `</script>`, `<img src=x onerror=1>` or a `javascript:` URL appears as inert text everywhere, including raw-data JSON, SVG labels and evidence lists (Task 9, `test_hostile_strings_are_inert`).
2. An OpenAPI path item with non-method keys (`parameters`, `summary`, `$ref`), an operation with no `operationId`, and a step bound by `operationPath` are counted correctly (Task 4, `test_path_item_noise_and_operation_path`).
3. A `journeys.md` with no fenced JSON block or an unterminated one is rejected with the file name and reason; with two blocks the last is used (Task 3, `test_journeys_doc_block_rules`).
4. Cyclic `depends_on` among journeys, and cyclic `dependsOn` among workflows, render without recursion errors and every station is drawn once (Task 7, `test_route_map_survives_a_cycle`).
5. A summary citing an id from a contract that was not supplied is treated as a missing id: replaced and listed, never an error (Task 5, `test_cite_into_absent_contract_is_replaced`).

---

### Task 1: Scenario contract 1.1.0 and the saved scenario set

**Files:**
- Modify: `test-integration/references/contracts/scenario.schema.json`
- Modify: `test-integration/references/contracts/examples/scenario.example.json`
- Modify: `test-integration/skills/integration-test-plan/SKILL.md:196-222` (Phase 6 steps 5 to 7)
- Test: `tests/test_itest_contracts.py`, `tests/test_itest_coupling.py`

**Interfaces:**
- Consumes: nothing.
- Produces: scenario contract `1.1.0` with two optional top-level arrays.
  - `doc_code_conflicts[]`: required `requirement_id` (string), `doc_claim` (string), `code_evidence` (string), `authority` (string), `verdict` (enum `likely_stale_doc`, `likely_code_defect`, `undetermined`).
  - `coverage_gaps[]`: required `id` (string), `axis` (enum `journey`, `requirement`), `verdict` (enum `covered`, `weak`, `missing`, `misleading`, `untested`, `contradicted`, `unobservable`); optional `note` (string).
  - The skill saves the emitted set as `<run_dir>/scenarios.json`.

- [ ] **Step 1: Write the failing tests** in `tests/test_itest_contracts.py`, class `TestScenarioContract`:

```python
def test_contract_1_1_0_adds_optional_conflicts_and_gaps(self):
    props = self.schema["properties"]
    self.assertNotIn("doc_code_conflicts", self.schema["required"])
    self.assertNotIn("coverage_gaps", self.schema["required"])
    conflict = props["doc_code_conflicts"]["items"]
    self.assertEqual(conflict["required"], ["requirement_id", "doc_claim", "code_evidence", "authority", "verdict"])
    self.assertEqual(
        conflict["properties"]["verdict"]["enum"], ["likely_stale_doc", "likely_code_defect", "undetermined"]
    )
    gap = props["coverage_gaps"]["items"]
    self.assertEqual(gap["required"], ["id", "axis", "verdict"])
    self.assertEqual(gap["properties"]["axis"]["enum"], ["journey", "requirement"])
    self.assertEqual(
        gap["properties"]["verdict"]["enum"],
        ["covered", "weak", "missing", "misleading", "untested", "contradicted", "unobservable"],
    )


def test_example_is_1_1_0_and_a_1_0_0_document_stays_valid(self):
    example = json.loads((CONTRACTS / "examples" / "scenario.example.json").read_text(encoding="utf-8"))
    self.assertEqual(example["contract_version"], "1.1.0")
    self.assertTrue(example["doc_code_conflicts"] and example["coverage_gaps"])
    old = {k: v for k, v in example.items() if k not in ("doc_code_conflicts", "coverage_gaps")} | {
        "contract_version": "1.0.0"
    }
    self.assertEqual(validate(old, self.schema), [])
```

and in `tests/test_itest_coupling.py`, class `TestCrossPluginCoupling`:

```python
def test_design_saves_the_scenario_set_with_conflicts_and_gaps(self):
    flat = " ".join(PLAN.read_text(encoding="utf-8").split())
    self.assertIn("`<run_dir>/scenarios.json`", flat)
    self.assertIn("`coverage_gaps[]`", flat)
    self.assertIn('`contract_version` `"1.1.0"`', flat)
```

- [ ] **Step 2: Run** `uv run pytest -q tests/test_itest_contracts.py tests/test_itest_coupling.py`. Expected: the three new tests FAIL.
- [ ] **Step 3: Edit the schema and example.** Add the two properties as specified; add to `contract_version` the description `"1.1.0 for documents written now. 1.1.0 added the optional doc_code_conflicts and coverage_gaps; a 1.0.0 document lacks them and stays valid."`. In the example set `contract_version` to `1.1.0`, add one conflict for `R1` with verdict `undetermined`, and gaps `{"id": "J2", "axis": "journey", "verdict": "weak"}` and `{"id": "R2", "axis": "requirement", "verdict": "untested"}`.
- [ ] **Step 4: Edit the skill.** Step 5 (Gap map): end with "Record the map as `coverage_gaps[]`, one entry per journey or requirement: `{ id, axis: journey | requirement, verdict }`." Step 6: say `doc_code_conflicts[]` is a top-level array of the scenario set. Step 7 (Emission): the set carries `contract_version` `"1.1.0"`, `doc_code_conflicts[]` and `coverage_gaps[]`, and is always saved as `<run_dir>/scenarios.json` before the plan is printed; the question about saving covers only the markdown plan.
- [ ] **Step 5: Run** `uv run pytest -q`. Expected: PASS.
- [ ] **Step 6: Commit**

```bash
git add test-integration/references/contracts/scenario.schema.json test-integration/references/contracts/examples/scenario.example.json test-integration/skills/integration-test-plan/SKILL.md tests/test_itest_contracts.py tests/test_itest_coupling.py
git commit -m "feat(test-integration): scenario contract 1.1.0 with doc_code_conflicts and coverage_gaps (#144)"
```

---

### Task 2: Summaries contract and the cross-linked fixture set

**Files:**
- Create: `report/references/contracts/summaries.schema.json`, `report/references/contracts/examples/summaries.example.json`
- Create: `tests/fixtures/run_report/full/` holding `stack.json`, `docs.json`, `personas.json`, `journeys.json`, `access-matrix.json`, `topology.json`, `synthesis.json`, `synthesis.exposure.json`, `exposure.json`, `resilience.json`, `scenarios.json`, `chaos-plan.json`, `journeys.md`, `shop.arazzo.yaml`, `openapi.json`, `openapi.yaml`, `summaries.json`
- Create: `tests/fixtures/run_report/summaries/bad-cite.json`, `tests/fixtures/run_report/summaries/malformed.json`
- Create: `tests/run_report_fixtures.py`
- Test: `tests/test_run_report_fixtures.py`

**Interfaces:**
- Consumes: scenario contract `1.1.0`, already at `test-integration/references/contracts/scenario.schema.json`.
- Produces:
  - Summaries contract `1.0.0`. Required: `contract_version`, `headline` (string), `lede` (string), `sections` (object, `additionalProperties: false`, optional keys = the nine section keys other than `overview`, whose prose is `headline` and `lede`; each value `{ "text": string, "cites": [string] }`, both required). Optional: `journeys` and `personas` (objects keyed by id, each value the same `{text, cites}` shape, expressed with `additionalProperties`), `findings[]` (required `kind`, a string whose description recommends `gap`, `drift`, `policy` or `tooling` (gap 14); `title`; `body`; `cites`). The schema's top-level `description` documents the cite table from Global Constraints.
  - `tests/run_report_fixtures.py`:
    - `FULL: Path`, `SUMMARIES: Path`, `SCHEMAS: dict[str, Path]` (fixture file name to its producer schema; `journeys.md` maps to `journeys.schema.json`; the YAML and OpenAPI files have no entry).
    - `copy_full(dest: Path, names: Iterable[str] | None = None) -> Path` copies the named fixture files (default: all).
    - `pairs(directory: Path, names: Iterable[str] | None = None) -> list[tuple[Path, Path | None]]` returns `(file, schema or None)` for each non-OpenAPI, non-summaries file present.
    - `class Element`, `class Document(HTMLParser)` ported from `tests/test_profile_html_report.py:18-64`, plus `Document.by_id(identifier) -> Element | None`, `Document.ids() -> list[str]` and `Element.classes -> set[str]`.

**Fixture ids (every file must agree):**

| Kind | Ids |
|---|---|
| Personas | `P1`, `P2` (human), `P3` (automation), `P4`, copied from `discover/references/contracts/examples/personas.example.json` |
| Journeys in `journeys.json` | `J1` kept (`P1`, critical, rank 1), `J2` kept (`P1`, depends on `J1`), `J3` trimmed (`P2`, with `trim_reason`), `J4` kept (`P3`, depends on `J1`); clusters `C1` = `J1`, `J2`, `J3` and `C2` = `J4`; `surface_coverage` `"3 of 5 public HTTP routes"` |
| `journeys.md` block | `J1`, `J2`, `J4` all `status: "kept"`; clusters `C1` = `J1`, `J2` and `C2` = `J4`; `personas` = the personas contract |
| Requirements | `R1`, `R2` (from `docs.example.json`) |
| Synthesis | `component:api`, `service:postgres-primary`, `network:postgres-5432` and the four packages of `synthesis.example.json`; `synthesis.exposure.json` adds `journey:J1` to one `required_for` |
| Exposure | journeys `J1`, `J2`, `J4`; links `J1` to `service:postgres-primary` `reachable`, `J2` to it `unresolved`, `J4` to it `not_reached` |
| Access matrix | one cell for each of `P1` to `P4` crossed with `J1`, `J2`, `J4`; the `P1`/`J2` cell carries a `doc_code_conflict` |
| Resilience, chaos plan | as their worked examples (finding and scenario ids `<dependency>/<mode>`) |
| Scenarios | `S1` (`J2`, `R1`), `S2` (no journey, `R2`), `S3` (`J1`); one conflict on `R1`; gaps `J4` `journey` `missing` and `R2` `requirement` `contradicted` |
| Arazzo | `J1` (steps `createOrder`, `getOrder`), `J2-cancel-order` (`dependsOn: [J1]`; step `cancelOrder`; one step bound by `operationPath` `{$sourceDescriptions.api.url}#/paths/~1orders~1{id}/get`), `J2-cancel-failure` (step `cancelOrder` with `$statusCode == 409`), `health-probe` (one step, `stepId` `probe`, `operationId` `getHealthz`) |
| OpenAPI | `POST /orders` `createOrder`; `/orders/{id}` with a path-level `parameters` key, `get` `getOrder` and `delete` with no `operationId`; `POST /orders/{id}/cancel` `cancelOrder`; `GET /reports` `listReports`. `openapi.yaml` is the same document in YAML |
| `summaries.json` | all nine sections; journeys `J1`, `J2`, `J4`; persona `P1`; two findings whose cites together use every prefix plus `service:postgres-primary` |
| `bad-cite.json` | `summaries.json` with four changes, still valid against the schema: section `journeys` cites `journey:J99`; the second finding cites `service:nope`; `journeys` gains key `J99`; nothing else differs |
| `malformed.json` | `sections` is a list |

Expected facts of the full set: 3 kept journeys, 4 personas, 2 clusters, 6 inventory dependencies, 3 scenarios, 8 chaos scenarios, 4 workflows, 5 operations of which 3 are covered, uncovered `DELETE /orders/{id}` and `listReports`, one step naming an operation the spec lacks (`health-probe` / `getHealthz`), one unlinked workflow (`health-probe`).

- [ ] **Step 1: Write the failing self-check test** `tests/test_run_report_fixtures.py`:

```python
def test_every_fixture_validates_against_its_producer_schema():
    for name, schema_path in SCHEMAS.items():
        data = _block(FULL / name) if name.endswith(".md") else json.loads((FULL / name).read_text(encoding="utf-8"))
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        assert validate(data, schema, base_dir=schema_path.parent) == [], name


def test_ids_agree_across_contracts():
    # contractrefs is discover's module; tests may import it
    assert contractrefs.persona_errors(personas) == []
    assert contractrefs.journey_errors(journeys, personas) == []
    assert contractrefs.matrix_errors(matrix, personas, journeys) == []
    assert {s["journey_id"] for s in scenarios["scenarios"]} - {None} <= kept
    assert {r for s in scenarios["scenarios"] for r in s["requirement_ids"]} <= requirement_ids
    assert {link["journey_id"] for link in exposure["links"]} <= kept
    assert {link["dependency_id"] for link in exposure["links"]} <= node_ids
    assert {f["dependency_id"] for f in resilience["findings"]} <= node_ids
    assert {s["dependency_id"] for s in chaos["scenarios"]} <= node_ids
    assert {g["id"] for g in scenarios["coverage_gaps"]} <= kept | requirement_ids


def test_summaries_examples_and_variants():
    schema = json.loads(SUMMARIES_SCHEMA.read_text(encoding="utf-8"))
    for path in (EXAMPLE, FULL / "summaries.json", SUMMARIES / "bad-cite.json"):
        assert validate(json.loads(path.read_text(encoding="utf-8")), schema) == [], path.name
    assert validate(json.loads((SUMMARIES / "malformed.json").read_text(encoding="utf-8")), schema) != []
    assert set(schema["properties"]["sections"]["properties"]) == {
        "personas",
        "journeys",
        "gaps",
        "stack",
        "dependencies",
        "exposure",
        "plans",
        "arazzo",
        "not-covered",
    }


def test_openapi_json_and_yaml_are_the_same_document():
    assert yaml.safe_load((FULL / "openapi.yaml").read_text(encoding="utf-8")) == json.loads(
        (FULL / "openapi.json").read_text(encoding="utf-8")
    )


def test_document_helper_finds_ids():
    doc = Document('<section id="a"><p class="x y">t</p></section>')
    assert doc.by_id("a").tag == "section" and doc.ids() == ["a"] and doc.root.all("p")[0].classes == {"x", "y"}
```

`validate` comes from `tests/schema_check.py`; `_block` extracts the last fenced `json` block. Load each document from `FULL` at module top: `journeys` is the `journeys.json` document, `matrix` the access matrix, `chaos` the chaos plan; `kept`, `requirement_ids` and `node_ids` are the sets of kept journey ids, `docs.requirements[].id` and `synthesis.graph.nodes[].id`.

- [ ] **Step 2: Run** `uv run pytest -q tests/test_run_report_fixtures.py`. Expected: FAIL (module and files missing).
- [ ] **Step 3: Write the summaries schema and example** as specified in Interfaces.
- [ ] **Step 4: Build the fixture files.** Start each contract from its worked example under `discover/references/contracts/examples/` or `test-integration/references/contracts/examples/`, then edit to the id table. Keep `target` and `ref` equal across synthesis, exposure, resilience and the chaos plan. Write `tests/run_report_fixtures.py`.
- [ ] **Step 5: Run** `uv run pytest -q tests/test_run_report_fixtures.py`. Expected: PASS.
- [ ] **Step 6: Commit**

```bash
git add report/references tests/fixtures/run_report tests/run_report_fixtures.py tests/test_run_report_fixtures.py
git commit -m "test(report): summaries contract and cross-linked run fixture set (#144)"
```

---

### Task 3: Input loading, recognition and validation

**Files:**
- Create: `report/scripts/runreport/__init__.py` (one docstring line), `report/scripts/runreport/schema.py`, `report/scripts/runreport/contractrefs.py`, `report/scripts/runreport/inputs.py`
- Modify: `pyproject.toml` (add `"runreport"` to `known-first-party`; add `"report/scripts"` to `[tool.ty.environment] extra-paths`)
- Test: `tests/test_run_report_inputs.py`

**Interfaces:**
- Consumes: `tests/fixtures/run_report/full/` and, from `tests/run_report_fixtures.py`: `FULL`, `SCHEMAS`, `copy_full(dest, names=None) -> Path`, `pairs(directory, names=None) -> list[tuple[Path, Path | None]]`.
- Produces:

```python
# schema.py: ported from discover/scripts/validate.py:38-152, same behavior and error strings
def resolve_refs(schema: object, base_dir: Path) -> object
def validate(instance: object, schema: dict, path: str = "$", base_dir: Path | None = None) -> list[str]

# contractrefs.py: a byte-identical copy of discover/scripts/contractrefs.py

# inputs.py
class ReportInputError(ValueError): ...
KINDS: tuple[str, ...]                      # Global Constraints order
FILE_NAMES: dict[str, str]                  # "stack.json" -> "stack", ...
SIGNATURES: dict[str, tuple[str, ...]]      # kind -> top-level required keys of its producer schema
SUPPORTED_VERSIONS: dict[str, tuple[str, ...]]
DEFAULT_VERSIONS = ("1.0.0",)
OUTPUTS: tuple[tuple[str, tuple[str, ...]], ...]   # (label, kinds that satisfy it), the 14 outputs below

@dataclass(frozen=True)
class InputSpec:
    path: Path
    schema: Path | None = None

@dataclass
class LoadedInput:
    kind: str
    name: str            # file name as supplied
    path: Path           # resolved
    sha256: str
    data: object         # parsed JSON or YAML; for journeys-doc, the fenced block
    validated: bool      # a schema was handed in and passed

@dataclass
class Bundle:
    inputs: dict[str, LoadedInput]     # by kind
    unrecognized: list[Path]
    notes: list[str]                   # which source was used when two compete
    diagnostics: list[str]             # "<file name>:<json path>: <message>"
    def data(self, kind: str) -> object | None
    def journeys(self) -> dict | None        # journeys-doc block, else journeys.json
    def trimmed(self) -> list[dict]          # trimmed candidates (gap 9)
    def personas(self) -> dict | None        # block-embedded personas when the doc is used, else personas.json
    def synthesis(self) -> dict | None       # synthesis-exposure, else synthesis
    def absent(self) -> list[str]            # OUTPUTS labels with no supplied kind

def load_bundle(specs: list[InputSpec], openapi: Path | None = None) -> Bundle
```

`OUTPUTS` labels and kinds: Stack (`stack`), Documentation (`docs`), Personas (`personas`, or a used `journeys-doc` that embeds personas), Access matrix (`access-matrix`), Journeys (`journeys`, `journeys-doc`), Confirmed journeys doc (`journeys-doc`), Topology (`topology`), Dependency synthesis (`synthesis`, `synthesis-exposure`), Exposure (`exposure`), Resilience (`resilience`), Integration scenarios (`scenarios`), Chaos plan (`chaos-plan`), Arazzo spec (`arazzo`), OpenAPI spec (`openapi`).

Rules `load_bundle` implements, beyond the Global Constraints kinds table:
- Files are read as UTF-8; JSON rejects `NaN`/`Infinity` (as `discover/scripts/reportlib/inputs.py:41-61` does); YAML uses `yaml.safe_load`. A `.json`, `.yaml` or `.yml` input that cannot be read or parsed is rejected whatever its name. A name-matched Arazzo file and the OpenAPI file must have a mapping at the root; any other YAML file that is not Arazzo by content is unrecognized. Suffixes other than `.json`, `.md`, `.yaml`, `.yml` are unrecognized without being opened.
- `journeys.md`: port the last-block rule from `discover/scripts/exposurelib/journeys.py:13-57`.
- Errors are `ReportInputError` with `"<file name>:<json path>: <message>"` (first schema error, plus `" (and N more)"`), `"<path>: cannot read input: ..."`, `"<file name>: invalid JSON: ..."`, `"<file name>: invalid YAML: ..."`, `"<file name>:$.contract_version: unsupported version '9.9.9'; expected one of '1.0.0'"`, or `"duplicate <kind> input: <a> and <b>"`.
- Schema `$ref`s resolve with `base_dir=schema.parent` (gap 4). A schema handed for an unrecognized file is ignored.
- Notes: with both journeys sources, `"journeys: using journeys.md (confirmed); journeys.json supplies trimmed candidates only"`; with both personas sources, `"personas: using the personas embedded in journeys.md (confirmed)"`; with both synthesis files, `"synthesis: using synthesis.exposure.json"`.
- Diagnostics: port `discover/scripts/reportlib/inputs.py:104-164`, running each check only when the contracts it needs are present, against `Bundle.journeys()` and `Bundle.personas()`.

- [ ] **Step 1: Write the failing tests** `tests/test_run_report_inputs.py`. Each builds a directory with `copy_full(tmp_path, names)` and calls `load_bundle([InputSpec(p, s) for p, s in pairs(tmp_path)], openapi)`.

```python
def test_full_set_loads_validated_with_no_diagnostics():        # every kind present, .validated True for each JSON kind, diagnostics == [], unrecognized == [], absent() == []
def test_contractrefs_copy_is_identical():                      # report/scripts/runreport/contractrefs.py bytes == discover/scripts/contractrefs.py bytes
def test_signatures_match_the_producer_schemas():               # SIGNATURES[kind] == tuple(schema["required"]) for every JSON kind, read from SCHEMAS and discovery.schema.json
def test_missing_schema_marks_not_validated():                  # InputSpec(stack.json, None) -> inputs["stack"].validated is False
def test_unrecognized_inputs_are_listed():                      # notes.txt, extra.json ({"a": 1}) and other.md -> all three in unrecognized, none raise
def test_recognized_by_keys_when_renamed():                     # stack.json copied as inventory.json -> kind "stack"; a config envelope example -> kind "discovery"
@pytest.mark.parametrize("name,edit,needle", [...])
def test_invalid_recognized_input_names_file_and_field():       # delete a required nested field with schema -> "stack.json:$.inventory"; wrong enum; name-matched file missing a top-level key without schema
@pytest.mark.parametrize("kind,version,ok", [("journeys", "1.1.0", True), ("stack", "1.1.0", False), ("scenarios", "1.1.0", True), ("synthesis", "1.0.0", True), ("exposure", "1.1.0", False)])
def test_supported_versions(kind, version, ok):
def test_nonstandard_json_numbers_fail():                       # NaN, Infinity
def test_unreadable_and_missing_inputs_fail():                  # nonexistent path -> "cannot read input"
def test_duplicate_kind_is_rejected_naming_both():              # two stack files in two directories
def test_journeys_doc_wins_and_keeps_trimmed_from_json():       # journeys() ids == ["J1","J2","J4"]; [t["id"] for t in trimmed()] == ["J3"]; note names journeys.md and "confirmed"
def test_only_journeys_doc_supplies_personas_too():             # names=["journeys.md"] -> personas()["personas"] has 4 entries; "Personas" not in absent()
def test_journeys_doc_block_rules():                            # no block -> error naming journeys.md; unterminated -> error; two blocks -> last used
def test_synthesis_exposure_is_preferred():                     # synthesis() is the enriched document; note recorded
def test_arazzo_recognized_by_name_and_by_content():            # shop.arazzo.yaml and the same file renamed workflows.yaml are kind "arazzo"; notes.yaml holding a list is unrecognized; arazzo.yaml holding a list raises; broken.yaml that does not parse raises
def test_openapi_json_and_yaml_load_the_same_data():
def test_schema_ref_resolves_inside_the_schema_directory():     # synthesis validates through its $refs; a schema whose $ref escapes its directory -> ReportInputError
def test_reference_diagnostics_name_id_and_file():              # J2 depends_on "J9" -> "journeys.json:$.candidates[1].depends_on[0]: unresolved journey identifier 'J9'"; matrix cell for unknown persona
def test_matrix_without_personas_notes_unchecked_ids():
```

- [ ] **Step 2: Run** `uv run pytest -q tests/test_run_report_inputs.py`. Expected: FAIL with `ModuleNotFoundError: runreport`.
- [ ] **Step 3: Implement** `schema.py`, copy `contractrefs.py`, implement `inputs.py`, and edit `pyproject.toml`.
- [ ] **Step 4: Run** `uv run pytest -q tests/test_run_report_inputs.py`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add report/scripts/runreport pyproject.toml tests/test_run_report_inputs.py
git commit -m "feat(report): explicit input loading with handed-in schemas (#144)"
```

---

### Task 4: Arazzo and OpenAPI reading with computed coverage

**Files:**
- Create: `report/scripts/runreport/apis.py`
- Test: `tests/test_run_report_apis.py`

**Interfaces:**
- Consumes: `runreport.inputs.ReportInputError`; parsed YAML or JSON data (plain `dict`s), from `load_bundle` or built in the test.
- Produces:

```python
METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")

@dataclass(frozen=True)
class Operation:
    operation_id: str | None
    method: str          # upper case
    path: str
    @property
    def label(self) -> str      # operation_id, else f"{method} {path}"

@dataclass(frozen=True)
class Step:
    step_id: str
    operation_id: str | None
    operation_path: str | None

@dataclass(frozen=True)
class Workflow:
    workflow_id: str
    summary: str | None
    steps: tuple[Step, ...]
    depends_on: tuple[str, ...]
    kind: str                    # "happy" | "failure" (gap 5)
    journey_id: str | None       # gap 6; None when unlinked
    index: int                   # position in workflows[]

@dataclass(frozen=True)
class Coverage:
    total: int
    covered: tuple[Operation, ...]
    uncovered: tuple[Operation, ...]
    unknown_steps: tuple[tuple[str, str, str], ...]   # (workflow_id, step_id, operationId or operationPath)
    def used_by(self, workflow: Workflow) -> tuple[Operation, ...]

def sanitize_id(journey_id: str) -> str
def read_operations(spec: object, name: str) -> list[Operation]
def read_workflows(doc: object, name: str, journey_ids: Iterable[str]) -> list[Workflow]
def coverage(workflows: list[Workflow], operations: list[Operation]) -> Coverage
```

- `read_operations` reads only `paths`; under each path item only `METHODS` keys count. `paths` missing or not a mapping raises `ReportInputError(f"{name}:$.paths: expected object")`.
- `read_workflows` raises `ReportInputError(f"{name}:$.workflows: expected array")`; a workflow without a string `workflowId`, or a step without a string `stepId`, raises with its JSON path.
- `covered` and `uncovered` keep the spec's order; `unknown_steps` keeps workflow then step order.
- A step covers an operation when its `operationId` equals the operation's, or its `operationPath` fragment `#/paths/<pointer-escaped path>/<method>` names it (`~1` is `/`, `~0` is `~`). A step that binds to nothing in the spec goes to `unknown_steps`.

- [ ] **Step 1: Write the failing tests** `tests/test_run_report_apis.py`, loading `shop.arazzo.yaml`, `openapi.json` and `openapi.yaml` from `FULL` with `yaml.safe_load`/`json.loads`:

```python
def test_full_fixture_coverage():
    cov = coverage(workflows, operations)
    assert cov.total == 5 and [o.label for o in cov.covered] == ["createOrder", "getOrder", "cancelOrder"]
    assert [o.label for o in cov.uncovered] == ["DELETE /orders/{id}", "listReports"]
    assert cov.unknown_steps == (("health-probe", "probe", "getHealthz"),)

def test_json_and_yaml_specs_give_the_same_operations():
def test_path_item_noise_and_operation_path():        # Review Focus 2: "parameters"/"summary"/"$ref" keys are not operations; the operationPath step covers getOrder
def test_workflow_kinds_and_links():
    by = {w.workflow_id: w for w in workflows}
    assert (by["J1"].kind, by["J1"].journey_id) == ("happy", "J1")
    assert (by["J2-cancel-failure"].kind, by["J2-cancel-failure"].journey_id) == ("failure", "J2")
    assert by["health-probe"].journey_id is None and by["J2-cancel-order"].depends_on == ("J1",)

def test_prefix_match_does_not_cross_ids():           # journeys J1 and J10: "J10-admin" links to J10; "J1_login" to J1; "J1x" to none
def test_sanitized_journey_ids_match():               # journey "checkout flow" links workflow "checkout-flow-happy"
def test_used_by_counts_distinct_operations():        # len(cov.used_by(by["J2-cancel-order"])) == 2
def test_structural_errors_name_file_and_field():     # workflows not a list; workflow without workflowId; spec without paths
def test_no_spec_means_no_coverage_call():            # read_workflows works with operations never read
```

- [ ] **Step 2: Run** `uv run pytest -q tests/test_run_report_apis.py`. Expected: FAIL with `ModuleNotFoundError`.
- [ ] **Step 3: Implement `apis.py`.**
- [ ] **Step 4: Run** `uv run pytest -q tests/test_run_report_apis.py`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add report/scripts/runreport/apis.py tests/test_run_report_apis.py
git commit -m "feat(report): structural Arazzo reading and computed OpenAPI coverage (#144)"
```

---

### Task 5: Report model, anchors and summaries checking

**Files:**
- Create: `report/scripts/runreport/model.py`, `report/scripts/runreport/summaries.py`
- Test: `tests/test_run_report_model.py`, `tests/test_run_report_summaries.py`

**Interfaces:**
- Consumes: `Bundle`, `load_bundle`, `InputSpec` from `runreport/inputs.py`; `Workflow`, `Coverage`, `read_operations`, `read_workflows`, `coverage` from `runreport/apis.py`; `validate` from `runreport/schema.py`; `report/references/contracts/summaries.schema.json`, read from the script's own plugin as `Path(__file__).resolve().parents[2] / "references" / "contracts" / "summaries.schema.json"`.
- Produces:

```python
# model.py
ANCHOR_KINDS = ("persona", "journey", "cluster", "scenario", "chaos", "workflow", "requirement", "dependency")
def anchor(kind: str, identifier: str) -> str

@dataclass
class Model:
    bundle: Bundle
    ids: dict[str, dict[str, dict]]               # anchor kind -> id -> record, contract order; "journey" holds kept and trimmed
    pointers: dict[tuple[str, str], tuple[str, str]]   # (anchor kind, id) -> (input file name, JSON pointer)
    kept: list[str]
    trimmed: list[str]
    cluster_of: dict[str, str]                    # kept journey id -> first cluster listing it
    journeys_of_persona: dict[str, list[str]]
    links_of_journey: dict[str, list[dict]]       # exposure links
    scenarios_of_journey: dict[str, list[str]]
    chaos_of_journey: dict[str, list[str]]        # via chaos scenarios' exposed_journeys
    workflows: list[Workflow]
    workflows_of_journey: dict[str, list[str]]
    coverage: Coverage | None                     # None without the OpenAPI spec
    diagnostics: list[str]                        # bundle.diagnostics, then cross-contract dangling references
    def exists(self, kind: str, identifier: str) -> bool

def build_model(bundle: Bundle) -> Model
def resolve_cite(model: Model, cite: str) -> tuple[str, str] | None     # (anchor kind, id)

# summaries.py
SECTION_KEYS = ("overview", "personas", "journeys", "gaps", "stack", "dependencies", "exposure", "plans", "arazzo", "not-covered")
SUMMARY_KEYS = SECTION_KEYS[1:]        # the keys a summaries file may carry under "sections"

@dataclass
class Accepted:
    text: str
    cites: list[tuple[str, str]]      # resolved (anchor kind, id), in order

@dataclass
class Prose:
    status: str                       # "used" | "absent" | "malformed"
    note: str | None                  # first schema or read error when malformed
    headline: str | None
    lede: str | None
    sections: dict[str, Accepted]
    journeys: dict[str, Accepted]
    personas: dict[str, Accepted]
    findings: list[dict]              # accepted findings, each with "cites" replaced by resolved pairs
    replaced: list[str]               # one line per dropped summary, e.g. "section journeys: unknown id journey:J99"

def schema_errors(path: Path) -> list[str]           # read, parse and schema-validate; [] when valid
def unresolved_cites(path: Path, model: Model) -> list[str]
def load_summaries(path: Path | None, model: Model) -> Prose
```

- The cross-contract diagnostics `build_model` adds, each as `"<file name>:<json path>: unresolved <kind> identifier '<id>'"` and only when the target contract was supplied: `scenarios[].journey_id`, `scenarios[].requirement_ids[]`, `doc_code_conflicts[].requirement_id`, `coverage_gaps[].id`, exposure `links[].journey_id` and `.dependency_id`, resilience `findings[].dependency_id`, chaos `scenarios[].dependency_id` and `.exposed_journeys[].journey_id`, workflow `dependsOn[]`.
- `load_summaries` never raises for a bad summaries file: unreadable, unparseable or schema-invalid gives `status="malformed"` with the note. A `{text, cites}` entry with any unresolved cite is dropped and one line goes to `replaced`; so is a `journeys` or `personas` entry keyed by an unknown id, and a finding with an unresolved cite. A version other than `1.0.0` is malformed.

- [ ] **Step 1: Write the failing tests.**

`tests/test_run_report_model.py`:

```python
def test_anchor_is_injective_and_html_safe():
    assert anchor("chaos", "service:postgres-primary/unavailable") == "chaos-service.3a.postgres-primary.2f.unavailable"
    assert anchor("journey", "a.b") != anchor("journey", "a:b") and re.fullmatch(r"[A-Za-z0-9_.-]+", anchor("journey", 'x"> y'))

def test_full_model_indexes():
    assert model.kept == ["J1", "J2", "J4"] and model.trimmed == ["J3"]
    assert model.cluster_of == {"J1": "C1", "J2": "C1", "J4": "C2"}
    assert model.journeys_of_persona["P1"] == ["J1", "J2"]
    assert model.scenarios_of_journey == {"J2": ["S1"], "J1": ["S3"]}
    assert model.workflows_of_journey["J2"] == ["J2-cancel-order", "J2-cancel-failure"]
    assert model.coverage.total == 5 and model.diagnostics == []
    assert model.pointers[("journey", "J2")] == ("journeys.md", "/candidates/1")

@pytest.mark.parametrize("cite,expected", [
    ("journey:J1", ("journey", "J1")), ("persona:P3", ("persona", "P3")), ("cluster:C2", ("cluster", "C2")),
    ("scenario:S1", ("scenario", "S1")), ("requirement:R2", ("requirement", "R2")),
    ("workflow:J2-cancel-failure", ("workflow", "J2-cancel-failure")),
    ("chaos:service:postgres-primary/error_response", ("chaos", "service:postgres-primary/error_response")),
    ("service:postgres-primary", ("dependency", "service:postgres-primary")), ("component:api", ("dependency", "component:api")),
    ("journey:J99", None), ("service:nope", None), ("nonsense", None)])
def test_resolve_cite(cite, expected):

def test_exposure_ids_match_synthesis_ids_or_are_diagnosed():   # change one link's dependency_id -> one diagnostic naming exposure.json and the id
def test_partial_bundles_build():                               # discovery only; only journeys.md; only scenarios.json: no exception, empty indexes
def test_no_spec_means_coverage_is_none():
```

`tests/test_run_report_summaries.py`:

```python
def test_valid_summaries_are_all_accepted():                    # status "used", set(prose.sections) == set(SUMMARY_KEYS), replaced == [], finding cites resolved to pairs
def test_bad_cite_is_replaced_and_listed():
    prose = load_summaries(SUMMARIES / "bad-cite.json", model)
    assert prose.status == "used" and "journeys" not in prose.sections and "stack" in prose.sections
    assert "J99" not in prose.journeys and len(prose.findings) == 1
    assert any("journey:J99" in line for line in prose.replaced) and any("service:nope" in line for line in prose.replaced)

def test_malformed_is_ignored_with_a_note():                    # status "malformed", note names "$.sections", no sections, no exception
def test_absent_summaries():                                    # load_summaries(None, model).status == "absent"
def test_unparseable_and_missing_files_are_malformed_not_errors():
def test_cite_into_absent_contract_is_replaced():               # Review Focus 5: model without scenarios.json; "scenario:S1" -> replaced
def test_schema_errors_and_unresolved_cites_helpers():          # schema_errors(malformed) non-empty; unresolved_cites(bad-cite) == ["journey:J99", "service:nope"] in document order, de-duplicated
```

- [ ] **Step 2: Run** `uv run pytest -q tests/test_run_report_model.py tests/test_run_report_summaries.py`. Expected: FAIL with `ModuleNotFoundError`.
- [ ] **Step 3: Implement `model.py` and `summaries.py`.**
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add report/scripts/runreport/model.py report/scripts/runreport/summaries.py tests/test_run_report_model.py tests/test_run_report_summaries.py
git commit -m "feat(report): cross-contract id index and summaries cite checking (#144)"
```

---

### Task 6: Page shell, raw-data controls, Overview and Not covered

**Files:**
- Create: `report/scripts/runreport/html.py`, `report/scripts/runreport/assets.py`, `report/scripts/runreport/page.py`, `report/scripts/runreport/render.py`, `report/scripts/runreport/frame.py`
- Modify: `tests/run_report_fixtures.py` (add `render`)
- Test: `tests/test_run_report_page.py`

**Interfaces:**
- Consumes: `Model`, `build_model`, `anchor` from `runreport/model.py`; `Prose`, `Accepted`, `load_summaries` from `runreport/summaries.py`; `Bundle` (`.absent()`, `.notes`, `.unrecognized`, `.inputs`), `InputSpec`, `load_bundle`, `OUTPUTS` from `runreport/inputs.py`; `Coverage` from `runreport/apis.py`; `copy_full`, `pairs`, `FULL`, `SUMMARIES`, `Document` from `tests/run_report_fixtures.py`.
- Produces:

```python
# html.py
def e(value: object) -> str                       # escape &, <, >, ", ' and \r (as discover/scripts/reportlib/html.py:9-10)
def details(summary_html: str, body_html: str, identifier: str | None = None) -> str
def evidence_of(record: object) -> list[str]      # strings in record["evidence"] and record["doc_evidence"]; a dict entry contributes its "site"

class RawData:
    def control(self, record: object, contract: str, pointer: str) -> str
    # '<details class="raw"><summary>Raw data</summary><div class="raw-body"><p class="raw-src">contract · pointer</p>
    #  <ul class="raw-evidence">...</ul><pre>indented JSON</pre></div></details>', never with the open attribute

# assets.py
STYLE: str
SCRIPT: str

# page.py
def render_page(*, title: str, headline: str, lede: str, figures: list[tuple[str, str]],
                sections: list[tuple[str, str, str]], footer_html: str) -> str
# sections are (key, heading, body_html) for keys "personas" .. "not-covered"; the header band carries id="overview"

# render.py
@dataclass
class Context:
    model: Model
    prose: Prose
    raw: RawData
    failures: list[str]                            # sections that could not be rendered
    def summary(self, key: str, templated: str) -> str      # the <p class="summary" data-source=...> plus cite links
    def link(self, kind: str, identifier: str, label: str | None = None) -> str   # <a href="#anchor"> when model.exists, else escaped text
    def record(self, kind: str, identifier: str) -> str     # RawData.control for an indexed record, using model.pointers

SECTIONS: list[tuple[str, str, Callable[[Context], str]]]   # (key, heading, function); this task registers only "not-covered"
def software_name(bundle: Bundle) -> str
def render_report(model: Model, prose: Prose, title: str | None = None) -> str

# frame.py
def figures(ctx: Context) -> list[tuple[str, str]]
def headline_and_lede(ctx: Context) -> tuple[str, str]
def not_covered_section(ctx: Context) -> str

# tests/run_report_fixtures.py (imports runreport inside the function)
def render(tmp_path: Path, names: Iterable[str] | None = None, summaries: Path | None = None,
           openapi: str | None = "openapi.json", title: str | None = None) -> str
# copy_full(tmp_path, names), load_bundle over pairs(tmp_path) with FULL-relative openapi (None for no spec),
# build_model, load_summaries(summaries, model), then render_report(model, prose, title)
```

Behavior:
- `render_report` is deterministic and does no I/O. Default title `f"Run report: {software_name(bundle)}"`; `software_name` ports `discover/scripts/reportlib/render.py:31-68`, tolerating absent `stack` and `docs`, ending at `"Unknown software"`.
- `render_report` calls each section function inside `try`; on `KeyError`, `TypeError`, `AttributeError`, `IndexError` or `ValueError` the body becomes `<p class="render-failure">This section could not be rendered: <ExceptionName>.</p>` and the section key goes to `ctx.failures`. The not-covered section runs last and lists them.
- Figures, in order: Journeys (kept count), Personas, Clusters, Dependencies (inventory dependency count), Scenarios, Arazzo workflows, Operations covered (`"3/5"`, or `"spec not supplied"`). A figure whose input is absent reads `"not run"`.
- Headline and lede: `prose.headline`/`prose.lede` when present, else templated from the counts.
- Not covered lists, each under its own `<h3>`: outputs not run (`bundle.absent()`), unrecognized inputs, an inputs table (file name, kind, SHA-256, "validated" or "not validated"), source notes (`bundle.notes`), operations no workflow reaches (or the journeys contract's `surface_coverage` text when the spec is absent), summaries status ("Summaries were not generated" when absent; the note when malformed) with the replaced count linking to `#replaced-summaries`, input diagnostics (`model.diagnostics`), and render failures.
- The footer holds `<ul id="replaced-summaries">` with one `<li>` per `prose.replaced` line, and the sentence "This report embeds contract data as supplied; it is only as secret-safe as its inputs."
- Style follows Eric's example page: a deep green top band (`#00463c`) with white headline text and a pale lime lede (`#e6f5c8`), a figures row under a thin rule, a sticky section nav on wide screens, cards with a colored left border, coral (`#d9432c`) only for trouble, `color-scheme: light dark`, tables that scroll sideways on narrow screens. An open `details.raw > .raw-body` is a fixed right-hand drawer at `min-width: 900px` and inline below it. `SCRIPT` closes other open raw drawers when one opens and closes the open one on Escape; it does nothing else.

- [ ] **Step 1: Write the failing tests** `tests/test_run_report_page.py`, rendering through `render` from `tests/run_report_fixtures.py`.

```python
def test_shell_has_band_nav_and_ordered_sections():             # <header id="overview">, <nav aria-label="Sections">, nav hrefs == section ids in SECTIONS order, one <h1>, one <title>
def test_csp_pins_the_inline_style_and_script():                # sha256 of STYLE and SCRIPT appear in the CSP meta; "default-src 'none'" present
def test_no_style_attributes_and_no_external_references():      # no element has a style attribute; no <link>, <img>; no src/href starting http
def test_figures_for_the_full_set():                            # ("Journeys","3"), ("Personas","4"), ("Clusters","2"), ("Dependencies","6"), ("Scenarios","3"), ("Arazzo workflows","4"), ("Operations covered","3/5")
def test_figures_without_spec_and_without_inputs():             # openapi=None -> "spec not supplied"; names=["journeys.md"] -> Scenarios "not run"
def test_headline_from_summaries_else_template():
def test_raw_control_is_closed_and_names_its_source():
    html = RawData().control({"id": "J1", "evidence": ["a.go:1"]}, "journeys.json", "/candidates/0")
    assert html.startswith('<details class="raw">') and " open" not in html
    assert "journeys.json" in html and "/candidates/0" in html and "<li>a.go:1</li>" in html
def test_summary_paragraph_marks_its_source():                  # ctx.summary("stack", "T") -> data-source="summary" with summaries, "template" without; cites become links
def test_link_falls_back_to_text_for_unknown_ids():             # ctx.link("journey", "J99") has no href
def test_not_covered_lists_absent_unrecognized_and_unvalidated(): # names=["journeys.md"] plus notes.txt: "Stack" under not run; notes.txt listed; "not validated" in the inputs table
def test_not_covered_lists_uncovered_operations_or_surface_coverage():  # "listReports" with the spec; "3 of 5 public HTTP routes" without it (journeys.json supplied)
def test_replaced_summaries_are_in_the_footer():                # bad-cite.json: #replaced-summaries has an <li> naming journey:J99
def test_malformed_and_absent_summaries_are_stated():           # "Summaries were not generated"; malformed note shown
def test_a_failing_section_does_not_fail_the_report(monkeypatch):  # append a section function that raises KeyError: page renders, has class render-failure, key listed in not-covered
def test_title_inference():                                     # port tests/test_profile_html_report.py:119-200 to software_name(): README title, explicit software_name, generic README title, repo root basename, "Unknown software"
```

- [ ] **Step 2: Run** `uv run pytest -q tests/test_run_report_page.py`. Expected: FAIL with `ModuleNotFoundError`.
- [ ] **Step 3: Implement the five modules.**
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add report/scripts/runreport/html.py report/scripts/runreport/assets.py report/scripts/runreport/page.py report/scripts/runreport/render.py report/scripts/runreport/frame.py tests/run_report_fixtures.py tests/test_run_report_page.py
git commit -m "feat(report): page shell, raw-data controls, overview and not-covered sections (#144)"
```

---

### Task 7: Personas and access, Journeys with the route map, Gaps and disagreements

**Files:**
- Create: `report/scripts/runreport/layout.py`, `report/scripts/runreport/people.py`, `report/scripts/runreport/journeys.py`, `report/scripts/runreport/findings.py`
- Modify: `report/scripts/runreport/render.py` (insert the three sections before `not-covered` in `SECTIONS`, in Global Constraints order), `report/scripts/runreport/assets.py` (styles for cards, matrix, map)
- Test: `tests/test_run_report_journeys.py`

**Interfaces:**
- Consumes: `Context` (`.model`, `.prose`, `.summary(key, templated)`, `.link(kind, identifier, label=None)`, `.record(kind, identifier)`, `.raw.control(record, contract, pointer)`) and `SECTIONS` from `runreport/render.py`; `Model` and `anchor` from `runreport/model.py`; `Bundle.journeys()`, `.trimmed()`, `.personas()`, `.data("access-matrix")`, `.data("scenarios")` from `runreport/inputs.py`; `Coverage.used_by(workflow)` from `runreport/apis.py`; `e` from `runreport/html.py`; `render(tmp_path, names=None, summaries=None, openapi="openapi.json", title=None) -> str` and `Document` from `tests/run_report_fixtures.py`.
- Produces:

```python
# layout.py
def layered(nodes: list[str], edges: list[tuple[str, str]]) -> dict[str, tuple[int, int]]
# (column, row) per node. edges are (from, depends_on). column = 0 with no in-set prerequisite, else 1 + the largest
# prerequisite column; an edge that would close a cycle (found walking nodes in list order) is ignored for layout.
# Rows number the nodes of a column in list order. Edges to names outside nodes are ignored.

# people.py
def personas_section(ctx: Context) -> str
# journeys.py
def route_map(ctx: Context) -> str         # one inline <svg role="img" aria-label=...>
def journeys_section(ctx: Context) -> str
# findings.py
def gaps_section(ctx: Context) -> str
```

Content each section must carry (HTML structure is the builder's, within these hooks):
- **Personas and access.** One card per persona with `id=anchor("persona", id)`: name, kind, description, use cases, its accepted summary paragraph when `prose.personas` has one, links to each of its journeys, a link to its matrix row (`href="#matrix-<same encoding>"`), and a raw-data control. Then the access matrix as a table: one row per persona (row `id="matrix-..."`), one column per kept journey, each cell `<td class="access access-<value>">` showing the access value, the condition when present, and `conflict` when `doc_code_conflict` is not null; a persona/journey pair with no cell shows "no cell recorded". A cell whose `access` is `unknown` never shows the word "allowed". Rows fall back to the persona id when no personas are supplied.
- **Journeys.** The route map first: one station per kept journey as `<a href="#journey-..."><circle class="station cN"/><text>id</text></a>`, one `<path class="track">` per `depends_on` edge between kept journeys, positions from `layered`, cluster color class `cN` by cluster index modulo 8, plus a legend naming each cluster. Then cards grouped by cluster in contract order under `<h3 id=anchor("cluster", id)>`, kept journeys outside every cluster under "Unclustered": each card `id=anchor("journey", id)` with name, persona link, cluster link, criticality, rank, the accepted journey summary or else the narrative, dependencies reached (exposure links with status `reachable`, linked), scenario links, chaos scenario links, workflow links, "N operations" (`len` of the distinct operations its workflows use, or "spec not supplied"), and a raw-data control. Then "Trimmed candidates": a table of id, name and `trim_reason` with row ids `anchor("journey", id)`.
- **Gaps and disagreements.** Each accepted finding as `<article class="finding finding-<kind>">` (`<kind>` is one of `gap`, `drift`, `policy`, `tooling`, else `other`; gap 14) with its kind label, title, body and cite links. Then templated entries: one per `scenarios.doc_code_conflicts[]` (requirement link, `doc_claim`, `code_evidence`, `authority`, `verdict`) and one per access-matrix cell with a conflict (persona link, journey link, `docs_say`, `code_says`, `note`), each with a raw-data control. With none of the three, the body says no gaps were recorded.

- [ ] **Step 1: Write the failing tests** `tests/test_run_report_journeys.py`, rendering through `render` and parsing with `Document`:

```python
def test_layered_layout_columns_and_rows():
    assert layered(["a", "b", "c"], [("b", "a"), ("c", "a")]) == {"a": (0, 0), "b": (1, 0), "c": (1, 1)}
def test_route_map_survives_a_cycle():                          # Review Focus 4: J1 <-> J2 cycle: layered returns both; route map has one station each and no RecursionError; same for a self-edge
def test_route_map_stations_and_tracks():                       # 3 circle.station; each wrapped in a link to its journey anchor; 2 path.track; classes c0 (J1, J2) and c1 (J4)
def test_journey_cards_grouped_by_cluster_with_cross_links():   # J2 card: persona link #persona-P1, cluster link #cluster-C1, scenario link to S1, workflow links to both J2 workflows, "2 operations"; J1 card links dependency service:postgres-primary
def test_trimmed_candidates_listed_with_reason():               # names without journeys.md: J3 row with its trim_reason, not among the cards
def test_unclustered_kept_journey_and_no_clusters_key():        # port tests/test_profile_html_report.py:594-615
def test_persona_cards_link_journeys_and_matrix_row():
def test_matrix_cells_and_conflict_flag():                      # P1/J2 cell has class access-conditional and the text "conflict"
def test_unknown_cell_with_conflict_never_says_allowed():       # port tests/test_profile_html_report.py:691-701
def test_matrix_missing_cell_and_missing_personas():            # port :636-653 and :703-713
def test_findings_then_templated_conflicts():                   # 2 article.finding; one entry linking requirement R1; one entry for the P1/J2 cell; a finding of kind "surprise" gets class finding-other
def test_sections_say_not_run_without_inputs():                 # names=["stack.json"]: personas, journeys sections contain "Not run"
def test_every_card_and_row_has_a_closed_raw_control():         # each persona card, journey card, trimmed row, finding entry contains details.raw without open
```

- [ ] **Step 2: Run** `uv run pytest -q tests/test_run_report_journeys.py`. Expected: FAIL.
- [ ] **Step 3: Implement** the four modules and register the sections.
- [ ] **Step 4: Run** `uv run pytest -q tests/test_run_report_journeys.py tests/test_run_report_page.py`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add report/scripts/runreport tests/test_run_report_journeys.py
git commit -m "feat(report): personas, access matrix, route map, journey cards and findings (#144)"
```

---

### Task 8: Stack and topology, Dependencies and health, Exposure and resilience, Test plans, Arazzo workflows

**Files:**
- Create: `report/scripts/runreport/system.py`, `report/scripts/runreport/plans.py`
- Modify: `report/scripts/runreport/render.py` (insert the five sections so `SECTIONS` holds all nine keys in Global Constraints order), `report/scripts/runreport/assets.py`
- Test: `tests/test_run_report_system.py`

**Interfaces:**
- Consumes: `Context` and `SECTIONS` from `runreport/render.py`; `layered(nodes: list[str], edges: list[tuple[str, str]]) -> dict[str, tuple[int, int]]` from `runreport/layout.py`; `Model`, `anchor` from `runreport/model.py`; `SECTION_KEYS` from `runreport/summaries.py`; `Bundle.data(kind)`, `.synthesis()` from `runreport/inputs.py`; `Workflow`, `Coverage` from `runreport/apis.py`; `render` and `Document` from `tests/run_report_fixtures.py`.
- Produces:

```python
# system.py
def stack_section(ctx: Context) -> str
def dependencies_section(ctx: Context) -> str
def exposure_section(ctx: Context) -> str
# plans.py
def plans_section(ctx: Context) -> str
def arazzo_section(ctx: Context) -> str
```

Content each section must carry:
- **Stack and topology.** Stack: primary language, languages with their shares, runtimes, package managers, build commands, monorepo, unknowns, confidence. Topology: shape, components, startup sequence, real dependencies, third parties, configuration mechanism, ports and endpoints, standup notes, assumptions. Then `<h3>Documentation and requirements</h3>` (gap 2): corpus and requirement counts, a requirements table with row ids `anchor("requirement", id)` showing id, statement or title, modality and authority where recorded, plus unavailable sources, deferred documents and open questions. A recorded `null` and an absent optional field read differently ("null (recorded)" versus "not supplied"). Each of the three blocks says "Not run" on its own when its contract is absent.
- **Dependencies and health.** From `bundle.synthesis()`: a table of categories with dependency count and status; per category a closed `<details>` holding one row per dependency with `id=anchor("dependency", id)`, name, lifecycle and a raw-data control; components listed with the same anchor kind. A graph `<svg>` drawn with `layered` over component nodes and dependencies of every category except `package`, with a sentence giving the package count (gap 12); every edge in a closed `<details>` table (from, to, kind, lifecycle); cycles listed; health conditions as a table (service, kind, subject link, expectation, required for, evidence).
- **Exposure and resilience.** Exposure: per journey, its links with dependency link and status worded "reachable", "not reached (not proof of absence)" or "unresolved", and the `statistics`; resilience: findings grouped by status (`gap`, `partial`, `not_assessable`, `covered`) with id, dependency link, failure mode, confidence and remediation count, each with a raw-data control.
- **Test plans.** The integration `boundary` (description, rationale, real, stubbed) as the lead block; scenarios grouped by journey (journey link as the group heading; "Cross-cutting" for `journey_id: null`) with row ids `anchor("scenario", id)` showing title, priority, provenance and requirement links; `coverage_gaps[]` as a table sorted `contradicted`, `misleading`, `untested`, `missing`, `weak`, `unobservable`, `covered`, each id linked by its axis; chaos scenarios as a table with row ids `anchor("chaos", id)` showing dependency link, failure mode, status, `priority.criticality` and `priority.rank`, and exposed-journey links. The scenario block and the chaos block each say "Not run" independently.
- **Arazzo workflows.** A table with row ids `anchor("workflow", workflowId)`: workflow id, kind ("happy path" or "failure path"), step count, `dependsOn` as workflow links, journey link or "unlinked". Then "Steps naming an operation the spec lacks" from `coverage.unknown_steps`, or "OpenAPI spec not supplied" when `model.coverage` is `None`.

- [ ] **Step 1: Write the failing tests** `tests/test_run_report_system.py`:

```python
def test_all_nine_sections_registered_in_order():               # [k for k, _, _ in SECTIONS] == list(SECTION_KEYS[1:])
def test_stack_and_topology_values_from_the_fixture():          # primary language, a build command, a component name, startup sequence text
def test_null_and_absent_fields_read_differently():             # port tests/test_profile_html_report.py:256-287
def test_requirement_rows_are_anchored_inside_stack_section():  # by_id(anchor("requirement","R1")) lies within section#stack
def test_dependency_rows_are_anchored_and_details_closed():     # 6 dependency anchors + component:api; no details in the section has open
def test_graph_omits_packages_and_states_their_count():         # svg has no node labeled package:...; text "4 packages"
def test_health_conditions_and_cycles_listed():
def test_large_inventory_renders_every_row():                   # synthesize 3,000 package dependencies in a copy of synthesis.json (no schema): 3,000 more dependency anchors, no render-failure
def test_exposure_wording_never_reads_as_safe():                # the J4 link text contains "not proof of absence"; "safe" does not appear in the section
def test_resilience_findings_grouped_by_status():
def test_scenarios_grouped_by_journey_with_cross_cutting():     # S2 under "Cross-cutting"; S1 row links requirement R1 and sits under a J2 link
def test_coverage_gaps_sorted_by_priority():                    # R2 (contradicted) row before J4 (missing) row
def test_chaos_rows_link_dependency_and_journeys():
def test_plans_blocks_degrade_independently():                  # without chaos-plan.json: scenarios present and chaos block says "Not run"
def test_arazzo_table_kinds_links_and_unknown_steps():          # 4 rows; "failure path" for J2-cancel-failure; health-probe "unlinked"; getHealthz under the lacks heading
def test_arazzo_without_spec():                                 # "OpenAPI spec not supplied"
def test_every_row_has_a_closed_raw_control():
```

- [ ] **Step 2: Run** `uv run pytest -q tests/test_run_report_system.py`. Expected: FAIL.
- [ ] **Step 3: Implement** `system.py` and `plans.py` and register the sections.
- [ ] **Step 4: Run** `uv run pytest -q tests/test_run_report_system.py tests/test_run_report_page.py tests/test_run_report_journeys.py`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add report/scripts/runreport tests/test_run_report_system.py
git commit -m "feat(report): stack, dependencies, exposure, test-plan and Arazzo sections (#144)"
```

---

### Task 9: The `project_report.py` CLI and whole-page guarantees

**Files:**
- Create: `report/scripts/project_report.py`, `report/scripts/runreport/output.py`
- Test: `tests/test_run_report_cli.py`, `tests/test_run_report_whole.py`

**Interfaces:**
- Consumes: `InputSpec`, `load_bundle`, `ReportInputError` from `runreport/inputs.py`; `build_model` from `runreport/model.py`; `load_summaries`, `schema_errors`, `unresolved_cites` from `runreport/summaries.py`; `render_report(model, prose, title=None)` from `runreport/render.py`; `copy_full`, `pairs`, `Document`, `FULL`, `SUMMARIES` from `tests/run_report_fixtures.py`.
- Produces:

```python
# output.py: copies of discover/scripts/reportlib/output.py:10-40, raising runreport's ReportInputError
def resolve_destination(output: Path, input_paths: list[Path]) -> Path
def write_report(output: Path, html: str, input_paths: list[Path]) -> None

# project_report.py
def main(argv: list[str] | None = None) -> int      # the CLI of Global Constraints
```

- Script header: `#!/usr/bin/env -S uv run --script`, then the PEP 723 block with `requires-python = ">=3.11"` and `dependencies = ["pyyaml>=6.0"]`.
- `--input` and `--schema` use custom `argparse.Action`s that build one ordered list of `InputSpec`. Usage errors (no `--input`; `--schema` before any `--input`; a second `--schema` for one input; `--out` missing in render mode; `--check-summaries` without `--summaries`) are one `{"error": "usage: ..."}` object on stderr and exit 2: subclass `ArgumentParser` and override `error`, as `discover/scripts/jsonargs.py` does, inside `project_report.py`.
- The collision check covers every input, schema, the OpenAPI file and the summaries file.
- `--open` calls `webbrowser.open(output.as_uri())` only after a successful write; a false return or an exception is a warning on stderr and exit 0, as `discover/scripts/profile_report.py:50-62` does today.

- [ ] **Step 1: Write the failing tests.**

`tests/test_run_report_cli.py` (call `project_report.main([...])`; an `args(directory)` helper turns `pairs()` into `--input`/`--schema` arguments):

```python
def test_renders_the_full_set(tmp_path, capsys):                # exit 0; stdout "Report saved: <out>" and "Browser: not requested"; file starts "<!doctype html>"
def test_schema_pairs_with_the_preceding_input():               # stack validated, docs (no --schema) "not validated" in the page
@pytest.mark.parametrize("argv,needle", [([], "--input"), (["--schema", "s.json"], "--schema"), (["--input", "a.json", "--schema", "s", "--schema", "t"], "--schema"), (["--input", "a.json"], "--out")])
def test_usage_errors_are_one_json_object(argv, needle, capsys):  # exit 2; json.loads(stderr)["error"] contains needle
def test_invalid_input_exits_2_and_preserves_output():          # port tests/test_profile_html_cli.py:61-102: existing out file bytes unchanged
def test_output_rules():                                        # .txt suffix; absent parent; out equal to an input, a schema, the spec, the summaries file; symlink alias (port :105-117)
def test_atomic_write_failure_preserves_output(monkeypatch):    # port :119-138 against runreport.output.os.replace
def test_browser_open_success_failure_and_no_open(monkeypatch): # port :140-165
def test_check_summaries_valid_invalid_and_usage(capsys):       # valid: exit 0, {"summaries":"valid","unresolved_cites":[]}; bad-cite: exit 0 with two cites; malformed: exit 1 and {"errors":[...]} on stderr, nothing written; without --summaries: exit 2
def test_malformed_summaries_still_render():                    # exit 0; page says the summaries were ignored
def test_unrecognized_input_is_listed_not_fatal():
```

`tests/test_run_report_whole.py` (render through `main` into `tmp_path`, parse with `Document`):

```python
PINNED_FULL_SHA256 = "<recorded in Step 4>"

def test_offline():                                             # no <link>, <img>, <iframe>; no src/href matching ^https?:// on any element; exactly one <style> and one <script>, neither with src
def test_every_internal_link_has_a_target():                    # every href="#x" has an element with id x; ids are unique
def test_cross_links_exist():                                   # anchors for P1..P4, J1, J2, J4, C1, C2, S1..S3, all 8 chaos ids, 4 workflows, R1, R2 are present
def test_raw_data_is_never_shown_by_default():                  # no <details> has open; every <pre> is inside details.raw
def test_no_section_failed_on_the_full_set():                   # "render-failure" absent
@pytest.mark.parametrize("names", [DISCOVERY_ONLY, DISCOVERY_ONLY + ["scenarios.json"], ["journeys.md"]])
def test_partial_runs_render(names):                            # exit 0, all ten section ids present, no render-failure, absent outputs named under not-covered, internal links resolve
def test_journeys_md_precedence_is_stated():                    # page text names journeys.md as the source used
def test_worked_examples_render():                              # each discover and test-integration worked example, copied under its recognized file name with its schema: exit 0, no render-failure
def test_openapi_spec_is_never_embedded():                      # a marker string placed in the spec's info.description and in a schema under components does not appear in the page
def test_openapi_json_yaml_and_absent():                        # same "3/5" figure for both; "spec not supplied" without
def test_summaries_valid_bad_cite_malformed_absent():           # p.summary with data-source="summary": 9 / 8 with a footer entry / 0 with the note / 0 with "not generated"; p.summary total is always 9
def test_hostile_strings_are_inert():                           # Review Focus 1: put '</script><script>alert(1)</script>', '<img src=x onerror=1>' and 'javascript:alert(1)' into a journey name, a persona description, an evidence string, a finding body and a workflowId; assert exactly one <script>, no <img>, no href starting "javascript:", and the strings appear as text
def test_malformed_unvalidated_input_degrades_one_section():    # exposure.json with links [{}] and no schema: exit 0; exposure section has render-failure; other sections intact
def test_render_is_deterministic_and_pinned():                  # two runs byte-identical; sha256 of the full set with summaries.json and openapi.json == PINNED_FULL_SHA256
```

`DISCOVERY_ONLY = ["stack.json", "docs.json", "personas.json", "journeys.json", "access-matrix.json", "topology.json"]`.

- [ ] **Step 2: Run** `uv run pytest -q tests/test_run_report_cli.py tests/test_run_report_whole.py`. Expected: FAIL with `ModuleNotFoundError: project_report`.
- [ ] **Step 3: Implement** `output.py` and `project_report.py`; fix any renderer defect the whole-page tests expose in the module that owns it.
- [ ] **Step 4: Record the digest.** Run the pinned test once, copy the actual SHA-256 from the assertion message into `PINNED_FULL_SHA256`, and run it again.
- [ ] **Step 5: Run** `uv run pytest -q tests/test_run_report_cli.py tests/test_run_report_whole.py tests/test_run_report_page.py tests/test_run_report_journeys.py tests/test_run_report_system.py`. Expected: PASS.
- [ ] **Step 6: Run the script the way a skill will:** `uv run --script report/scripts/project_report.py --input tests/fixtures/run_report/full/stack.json --out "$TMPDIR/run-report.html"`. Expected: `Report saved:` and exit 0.
- [ ] **Step 7: Commit**

```bash
git add report/scripts/project_report.py report/scripts/runreport tests/test_run_report_cli.py tests/test_run_report_whole.py
git commit -m "feat(report): project_report CLI with offline, anchor and partial-run guarantees (#144)"
```

---

### Task 10: Register the `report` plugin with `report:project` and `report:profile`

**Files:**
- Create: `report/.claude-plugin/plugin.json`, `report/requirements.json`, `report/skills/project/SKILL.md`, `report/skills/profile/SKILL.md`
- Generated (commit the output of `uv run scripts/gen_codex_manifests.py`): `report/.codex-plugin/plugin.json`, `report/skills/profile/agents/openai.yaml`, `.agents/plugins/marketplace.json`
- Modify: `.claude-plugin/marketplace.json`, `scripts/verify-marketplace.sh:42-53` (add `"report:development:profile,project"` to `PLUGINS`) and `:115-131` (add `"report/scripts/project_report.py"` to `SCRIPTS`), `README.md:3` ("Ten plugins" becomes "Eleven plugins") and a new `### report` section under `## Plugins`, `docs/ARCHITECTURE.md` (graph and a `### report` catalog section)
- Modify (one sentence each): `discover/skills/{stack,docs,personas,journeys,access-matrix,topology,synthesize,exposure,resilience}/SKILL.md`
- Modify: `tests/test_shortcut_skills.py`
- Test: `tests/test_report_skills.py`

**Interfaces:**
- Consumes: the script CLI (Global Constraints), implemented in `report/scripts/project_report.py`; `report/references/contracts/summaries.schema.json` and `examples/summaries.example.json` beside it.
- Produces:
  - `report:project`, invoked by name with a list of files, each optionally with its schema path, plus an optional OpenAPI file, output path, title and `--no-open`.
  - `report:profile` (user-invoked shortcut, `disable-model-invocation: true`).
  - The discover sentence, exact text, with `<name>` the skill's own schema basename (`stack`, `docs`, `personas`, `journeys`, `access-matrix`, `topology`, `synthesis`, `exposure`, `resilience`): "When the invoking skill asks for this contract's schema, also reply with the absolute path of `${CLAUDE_PLUGIN_ROOT}/references/contracts/<name>.schema.json`."

`plugin.json`: `name` `report`, `version` `0.1.0`, `author` `{ "name": "efitz" }`, description: "Run report toolkit: render every saved discovery and planning output of a run as one offline HTML page with plain-language summaries and raw contract data one click away (project), and profile a project end to end before rendering it (profile). Reads only the files it is handed; runs no discovery." The marketplace entry repeats the description with `"source": "./report"`, `"category": "development"`.

`requirements.json`: one tool, `uv`, `"required": true`, probe `["uv", "--version"]`, `why` "project runs project_report.py via uv run --script, which installs PyYAML for the Arazzo and OpenAPI inputs; there is no python3 fallback", and the same `install` object as `discover/requirements.json`'s `uv` entry.

`report/skills/project/SKILL.md` must state, in this order:
1. Usage: `/report:project --input <file> [--schema <schema>]... [--openapi <file>] [--out <file.html>] [--title <text>] [--no-open]`, and that an invoking skill hands the same list by name.
2. Inputs are explicit: never search a repository or temp directory, never read the target's source, never run discovery. The kinds table by file name. A file without a schema is rendered and marked "not validated".
3. Output: the caller's `--out`; else `run-report.html` in the run directory the invoking skill handed over; else in a fresh `mktemp -d` directory. Never inside the target repository.
4. Summaries: ask the harness for one subagent on its smallest fast model tier (examples, not requirements: Haiku on Claude Code through the subagent model override, GPT Luna, Gemini Hydrogen). Hand it the input paths, `${CLAUDE_PLUGIN_ROOT}/references/contracts/summaries.schema.json`, the example beside it and the cite table; it writes `summaries.json` beside the report output, reads only those files, and replies with the path. Include the line `**No-subagent fallback:** If your harness cannot choose a model or dispatch a subagent, write the summaries file yourself in the main session, from the saved contracts only.`
5. Check: run the script with `--check-summaries`. Exit 1: dispatch once more, handing over the errors; if it fails again, render without `--summaries` and say so. Unresolved cites need no action: the renderer replaces them and lists each one.
6. Render: the full command with `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/project_report.py"`; pass `--open` unless the caller gave `--no-open`. Exit 2 means nothing was written; report the error and do not relocate the output.
7. Reply with the saved path, the browser status, which outputs were not run, which inputs were unrecognized or not validated, and how many summaries were replaced. The report embeds contract data as supplied.

`report/skills/profile/SKILL.md`: the body of `discover/skills/project-profile/SKILL.md`, with these changes: frontmatter `name: profile`; a preflight step that stops with an install message when any of the six `discover` skills is unavailable (name the six in chain order there, and name `report:project` nowhere before step 7: `test_chain_order_is_pinned` reads the first occurrence of each backticked `plugin:skill` token); the temp directory template `report-profile-XXXXXX`; each `discover:<skill>` step also asks for the contract's schema path; step 7 invokes `report:project` with the six saved files, each with its reported schema path, the artifact directory as the run directory, and `[--out <file.html>] [--title <text>] [--no-open]`; usage `/report:profile ...` with bare form `/profile`; the first rule reads "This shortcut chains `discover` skills and `report:project`; it needs the `discover` plugin." Keep the sentences that `test_project_profile_hands_topology_the_stack_contract` and `test_project_profile_hands_access_matrix_all_four_contracts` in `tests/test_shortcut_skills.py` assert. Do not use the word "subagent" in this file: `tests/test_plugin_structure.py` requires a `**No-subagent fallback:**` line in any skill that does.

`docs/ARCHITECTURE.md`: add to the Mermaid graph

```
  subgraph report["report — unified run report"]
    r_project["project — one offline HTML run report"]
    r_profile["profile"]
  end
  r_profile -- "orchestrates" --> p_stack
  r_profile -- "orchestrates" --> p_docs
  r_profile -- "orchestrates" --> p_personas
  r_profile -- "orchestrates" --> p_journeys
  r_profile -- "orchestrates" --> p_matrix
  r_profile -- "orchestrates" --> p_topo
  r_profile -- "saved contracts and schema paths" --> r_project
```

and a `### report` catalog section with one row per skill (value produced, outputs, consumes). Then run the Mermaid check from Global Constraints.

- [ ] **Step 1: Write the failing tests.**

`tests/test_report_skills.py`:

```python
def test_plugin_is_registered():                                # plugin.json name/version "0.1.0"; marketplace category "development"; verify script has "report:development:profile,project" and "report/scripts/project_report.py"; README says "Eleven plugins" and has "### report"
def test_requirements_declare_uv_as_required():
def test_project_flags_are_the_ones_the_parser_accepts():       # every --flag in report/skills/project/SKILL.md is in the script's --help or is "--no-open" or "--script"
def test_project_never_searches_and_names_the_fallback():       # "**No-subagent fallback:**", "never search", "smallest fast model tier", "Haiku", "GPT Luna", "Gemini Hydrogen", "--check-summaries", "not validated"
def test_project_command_parses_with_the_real_parser():         # the uv run command line in the skill, with placeholders replaced by fixture paths, parses and renders
def test_profile_preflights_discover_and_hands_schema_paths():  # "discover plugin", "schema path", "report-profile-XXXXXX", "`report:project`"
@pytest.mark.parametrize("skill,schema", NINE)
def test_discover_skills_offer_their_schema_path(skill, schema): # the exact sentence, whitespace-flattened
def test_architecture_names_the_report_plugin():                # 'subgraph report[', 'r_profile -- "saved contracts and schema paths" --> r_project', "### report"
```

`tests/test_shortcut_skills.py`: make chains plugin-qualified and allow one cross-plugin shortcut.

```python
SHORTCUTS = {
    ("discover", "dependency-model"): ["discover:synthesize", "discover:dependency-report"],
    ("discover", "project-profile"): [
        "discover:stack",
        "discover:docs",
        "discover:personas",
        "discover:journeys",
        "discover:access-matrix",
        "discover:topology",
        "discover:project-report",
    ],
    ("report", "profile"): [
        "discover:stack",
        "discover:docs",
        "discover:personas",
        "discover:journeys",
        "discover:access-matrix",
        "discover:topology",
        "report:project",
    ],
    ("test-api-fuzzing", "api-fuzz"): [
        "test-api-fuzzing:init",
        "test-api-fuzzing:run",
        "test-api-fuzzing:report",
        "test-api-fuzzing:analyze",
    ],
    ("test-api-workflows", "api-workflows"): ["test-api-workflows:init", "test-api-workflows:arazzo"],
}
CROSS_PLUGIN = {("report", "profile")}
```

`test_names_only_skills_in_its_own_plugin` becomes `test_names_only_existing_skills_of_its_chain`: every backticked `plugin:skill` reference other than the shortcut itself is in its chain and has a `SKILL.md`; a shortcut outside `CROSS_PLUGIN` references only its own plugin. `test_chain_order_is_pinned` compares `f"{plugin}:{skill}"` tokens. Add `test_report_profile_hands_topology_and_access_matrix_their_contracts`, asserting on `split("report", "profile")` the same sentences the two `test_project_profile_hands_*` tests assert for `project-profile`.

- [ ] **Step 2: Run** `uv run pytest -q tests/test_report_skills.py tests/test_shortcut_skills.py`. Expected: FAIL.
- [ ] **Step 3: Create the plugin files and both skills; edit the nine discover skills, the marketplace, the verify script, README and ARCHITECTURE.**
- [ ] **Step 4: Run** `uv run scripts/gen_codex_manifests.py` and the Mermaid check from Global Constraints.
- [ ] **Step 5: Run** `uv run pytest -q`, `uv run scripts/gen_codex_manifests.py --check` and `bash scripts/verify-marketplace.sh`. Expected: all pass; the verify script ends "All structural checks passed".
- [ ] **Step 6: Commit**

```bash
git add report .agents/plugins/marketplace.json .claude-plugin/marketplace.json scripts/verify-marketplace.sh README.md docs/ARCHITECTURE.md discover/skills tests/test_report_skills.py tests/test_shortcut_skills.py
git commit -m "feat(report): register the report plugin with project and profile skills (#144)"
```

---

### Task 11: Retire `discover:project-report` and `discover:project-profile`

**Files:**
- Delete: `discover/skills/project-report/`, `discover/skills/project-profile/` (including `agents/openai.yaml`), `discover/scripts/profile_report.py`, `discover/scripts/reportlib/render.py`
- Delete: `tests/test_profile_html_report.py`, `tests/test_profile_html_inputs.py`, `tests/test_profile_html_cli.py`
- Modify: `discover/scripts/reportlib/inputs.py` (keep only the module docstring, `ReportInputError`, `Artifact`, `_reject_json_constant`, `read_artifact`; remove lines 8-16, 33-38 and 64-197)
- Modify: `tests/test_reportlib_page.py` (remove `PINNED_PROFILE_SHA256`, `_artifact`, `_example_bundle`, `test_profile_report_bytes_are_unchanged` and the `ProfileBundle`/`render_report` imports), `tests/test_reportlib_output.py:16` (drop `"profile_report.py"`), `tests/discover_origins.py:11-31` (remove `"project-report"`; `SHORTCUT_SKILLS = ("dependency-model",)`), `tests/test_shortcut_skills.py` (remove the `("discover", "project-profile")` entry and the two `test_project_profile_hands_*` tests), `tests/test_dependency_model_coupling.py:313-317` (skill list without the two names), `tests/fixtures/exposure/gate_skills.json:87-99`
- Modify: `scripts/verify-marketplace.sh` (the `discover:` entry of `PLUGINS`), `.claude-plugin/marketplace.json` and `discover/.claude-plugin/plugin.json` (description), `discover/requirements.json:36`, `README.md` (the upgrade-table row naming `discover:project-report`; the `### discover` section), `docs/ARCHITECTURE.md` (every line `rg -n "project-report|project-profile|p_report" docs/ARCHITECTURE.md` prints). Earlier commits on this branch inserted lines into both documents, so locate by text, not by line number
- Generated: `discover/.codex-plugin/plugin.json`, `.agents/plugins/marketplace.json`

**Interfaces:**
- Consumes: `report/skills/project/SKILL.md`, `report/skills/profile/SKILL.md` and `report/scripts/project_report.py`, already in the repo.
- Produces: `discover` with 17 skills: `access-matrix,config,dependency-model,dependency-report,docs,exposure,journeys,network,package,personas,platform,resilience,security,service,stack,synthesize,topology`. `reportlib` keeps `assets.py`, `html.py`, `page.py`, `output.py`, `exposure.py` and the trimmed `inputs.py`, which `exposure_report.py`, `resilience_report.py` and `resiliencelib/render.py` import.

Disposition of the deleted tests (nothing else is lost):

| Old tests | Disposition |
|---|---|
| Title inference (`test_profile_html_report.py:119-200`) | Retargeted: `tests/test_run_report_page.py::test_title_inference` |
| Stack, docs, deployment fidelity (`:204-383`) | Replaced: `tests/test_run_report_system.py` |
| Hostile strings (`:410-437`, `:655-669`, `:729-753`) | Replaced: `tests/test_run_report_whole.py::test_hostile_strings_are_inert` |
| Journeys, clusters, trimmed, graph (`:439-468`, `:565-615`, `:715-766`) | Replaced: `tests/test_run_report_journeys.py` |
| Personas and matrix (`:546-563`, `:617-653`, `:691-713`) | Replaced: `tests/test_run_report_journeys.py` |
| Determinism and the digest pin | Replaced: `tests/test_run_report_whole.py::test_render_is_deterministic_and_pinned` |
| Loader versions, numbers, diagnostics (`test_profile_html_inputs.py`) | Replaced: `tests/test_run_report_inputs.py` |
| "Missing required contract fails" | Dropped: a missing output renders "not run" (spec Goals) |
| `--support` files | Dropped: an unrecognized file is listed instead (spec Decision 4) |
| Default output path | Dropped: `--out` is required by the script; the skill chooses the default |
| CLI output, atomic write, browser, JSON errors (`test_profile_html_cli.py`) | Retargeted: `tests/test_run_report_cli.py` |

- [ ] **Step 1: Write the failing tests.** Add to `tests/test_report_skills.py` (it exists, with `REPO` defined):

```python
def test_discover_no_longer_ships_the_retired_skills_or_script():
    for path in (
        "discover/skills/project-report",
        "discover/skills/project-profile",
        "discover/scripts/profile_report.py",
        "discover/scripts/reportlib/render.py",
    ):
        assert not (REPO / path).exists(), path
    text = (REPO / "discover" / "scripts" / "reportlib" / "inputs.py").read_text(encoding="utf-8")
    assert "load_profile" not in text and "contractrefs" not in text and "def read_artifact" in text


def test_no_doc_or_manifest_names_the_retired_skills():
    for path in (
        "README.md",
        "docs/ARCHITECTURE.md",
        ".claude-plugin/marketplace.json",
        "discover/.claude-plugin/plugin.json",
        "discover/requirements.json",
        "scripts/verify-marketplace.sh",
    ):
        text = (REPO / path).read_text(encoding="utf-8")
        assert "project-report" not in text and "project-profile" not in text, path
    assert "`profile:report` is now `report:project`" in (REPO / "README.md").read_text(encoding="utf-8")
```

- [ ] **Step 2: Run** `uv run pytest -q tests/test_report_skills.py`. Expected: the two new tests FAIL.
- [ ] **Step 3: Delete and trim the files listed.** After trimming `inputs.py`, run `uv run pytest -q tests/test_exposure_report.py tests/test_resilience_report.py tests/test_resilience_skill.py tests/test_reportlib_page.py tests/test_reportlib_output.py`. Expected: PASS (the standalone pages still import what they need).
- [ ] **Step 4: Update the gate fixture.** In `tests/fixtures/exposure/gate_skills.json` change the `profile-report` entry to `"entry_point": "/report:project"`, `"expect_node": {"file": "report/scripts/project_report.py", "name": "main"}` and first evidence `"report/scripts/project_report.py:<line of def main>"`. Run `uv run pytest -q tests/test_exposure_gate.py`. Expected: PASS.
- [ ] **Step 5: Update tests, manifests and docs.** README: remove the `project-profile` and `project-report` bullets; rewrite the paragraph that begins "The project skills (" to describe them without `project-report`, pointing readers to `/report:profile`; the upgrade-table row reads "`profile:report` is now `report:project`". ARCHITECTURE: remove node `p_report` and its six `--> p_report` edges; replace the paragraph that begins "`discover:project-report` consumes" with one describing `report:project`; remove the `project-report` and `project-profile` catalog rows; the "Understand an unfamiliar repo" entry starts at `/profile` and runs the six `discover` skills then `report:project`. Descriptions in `marketplace.json` and `discover/.claude-plugin/plugin.json` drop "and render saved artifacts as one HTML summary (project-report)" and say "The dependency-model shortcut chains a whole run." `discover/requirements.json:36` drops "and project-report". Run `uv run scripts/gen_codex_manifests.py` and the Mermaid check from Global Constraints.
- [ ] **Step 6: Run** `uv run pytest -q`, `uv run scripts/gen_codex_manifests.py --check` and `bash scripts/verify-marketplace.sh`. Expected: all pass.
- [ ] **Step 7: Commit** (use `git rm -r` for the deletions; review `git status --short` before staging)

```bash
git add -u discover tests scripts/verify-marketplace.sh .claude-plugin/marketplace.json .agents/plugins/marketplace.json README.md docs/ARCHITECTURE.md
git commit -m "feat(discover)!: retire project-report and project-profile in favor of the report plugin (#144)"
```

---

### Task 12: Run-end hooks, version moves and exit criteria

**Files:**
- Modify: `test-integration/skills/integration-test-plan/SKILL.md` (Phase 3 lines 85-89; a new Phase 6 step 9), `test-integration/skills/chaos-plan/SKILL.md` (a new Procedure step 10 after line 120), `test-api-workflows/skills/arazzo/SKILL.md` (a new `## Run report` section after `## Validation`)
- Modify: `docs/ARCHITECTURE.md` (three dashed edges; catalog rows for the three skills), `README.md` (`### test-integration` and `### test-api-workflows` sections)
- Modify: `discover/.claude-plugin/plugin.json`, `test-integration/.claude-plugin/plugin.json`, `test-api-workflows/.claude-plugin/plugin.json` (versions); generated `.codex-plugin/plugin.json` of each
- Test: `tests/test_report_hooks.py`

**Interfaces:**
- Consumes: `report:project` (`report/skills/project/SKILL.md`); the sentence "When the invoking skill asks for this contract's schema, also reply with the absolute path of ..." already in nine `discover` skills; `<run_dir>/scenarios.json`, which `integration-test-plan` step 7 already saves; graph nodes `r_project`, `i_design`, `i_chaos`, `o_arazzo` already in `docs/ARCHITECTURE.md`.
- Produces: three optional hooks. Each one reads: when `report:project` is an available skill, invoke it by name with the files below; when it is not, say "The run report was skipped: the `report` plugin is not installed." and end as the skill does today.

Hook text requirements:
- **integration-test-plan.** Phase 3: each discovery reply also carries the schema path the skill reported. New step 9, "Run report", after conflict disposition (line 170's "these eight steps" becomes "these nine steps"): hand `report:project` the run directory and `<run_dir>/stack.json`, `docs.json`, `personas.json`, `journeys.json`, `topology.json`, each with the schema path its skill reported (a file whose schema path was not reported is handed without one); `<run_dir>/scenarios.json` with `${CLAUDE_PLUGIN_ROOT}/references/contracts/scenario.schema.json`; and the target repo's `docs/journeys.md` with the journeys schema path.
- **chaos-plan.** New step 10, "Run report": hand `report:project` `<plan_dir>` as the run directory, `<plan_path>` with `${CLAUDE_PLUGIN_ROOT}/references/contracts/chaos-plan.schema.json`, and the resilience, synthesis and exposure files this run used, each with the schema path its discover skill reported in this session, or without one. This file must contain no `--` option that `chaos_plan.py` and `chaos_report.py` do not accept, and must not contain the word "subagent" in any spelling: `tests/test_chaos_skill.py:91-92` and `:208-233` enforce both. Write the hook as prose with no flags.
- **arazzo.** New section: hand `report:project` the journeys doc, the Arazzo file just written, and the `openapi_spec` path from `.local/openapi/config.yaml` as the OpenAPI spec. No schema belongs to this plugin, so the journeys doc is handed with the journeys schema path only when the session already holds it. Do not use the word "subagent" (the skill has no fallback marker). `api-workflows` is not edited.
- **Docs.** ARCHITECTURE edges `i_design -. "run-end report, optional" .-> r_project`, `i_chaos -. "run-end report, optional" .-> r_project`, `o_arazzo -. "run-end report, optional" .-> r_project`. In the README bullet and ARCHITECTURE rows for `chaos-plan`, add no backticked file name and no `--` option: `tests/test_chaos_skill.py:652-676` checks every such token against the chaos scripts.

- [ ] **Step 1: Write the failing tests** `tests/test_report_hooks.py`:

```python
HOOKS = {"integration-test-plan": ITEST / "skills/integration-test-plan/SKILL.md",
         "chaos-plan": ITEST / "skills/chaos-plan/SKILL.md", "arazzo": OPENAPI / "skills/arazzo/SKILL.md"}

@pytest.mark.parametrize("name", HOOKS)
def test_hook_is_optional_and_by_name(name):                    # "`report:project`" present; "The run report was skipped: the `report` plugin is not installed." present; no "report/scripts" and no "project_report.py"
def test_itest_hands_its_scenarios_with_its_own_schema():       # "`<run_dir>/scenarios.json`" and "scenario.schema.json" in the Run report step; "docs/journeys.md" named
def test_chaos_hook_has_no_foreign_flags():                     # "--input", "--schema", "--openapi" absent from chaos-plan/SKILL.md
def test_arazzo_hands_the_openapi_spec_and_shortcut_is_untouched():  # "openapi_spec" inside "## Run report"; "report:project" not in api-workflows/SKILL.md
def test_requirements_are_unchanged():                          # test-integration tools == ["uv"]; test-api-workflows tool names unchanged (gap 1)
def test_architecture_has_three_optional_edges():
```

- [ ] **Step 2: Run** `uv run pytest -q tests/test_report_hooks.py`. Expected: FAIL.
- [ ] **Step 3: Write the three hooks and the doc edits; run the Mermaid check from Global Constraints.**
- [ ] **Step 4: Run** `uv run pytest -q`, `uv run scripts/gen_codex_manifests.py --check` and `bash scripts/verify-marketplace.sh`. Expected: all pass.
- [ ] **Step 5: Commit the hooks**

```bash
git add test-integration/skills test-api-workflows/skills/arazzo/SKILL.md docs/ARCHITECTURE.md README.md tests/test_report_hooks.py
git commit -m "feat: run-end report hooks in integration-test-plan, chaos-plan and arazzo (#144)"
```

- [ ] **Step 6: Move the versions.** Add this test to `tests/test_report_hooks.py` and run `uv run pytest -q tests/test_report_hooks.py` to see it FAIL:

```python
def test_versions():
    want = {"report": "0.1.0", "discover": "2.0.0", "test-integration": "1.4.0", "test-api-workflows": "0.3.0"}
    for plugin, version in want.items():
        for manifest in (".claude-plugin", ".codex-plugin"):
            assert (
                json.loads((REPO / plugin / manifest / "plugin.json").read_text(encoding="utf-8"))["version"] == version
            )
```

Then set `discover` `2.0.0`, `test-integration` `1.4.0`, `test-api-workflows` `0.3.0` in each `.claude-plugin/plugin.json` and run `uv run scripts/gen_codex_manifests.py`.
- [ ] **Step 7: Run all five exit criteria and show each result**

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run scripts/gen_codex_manifests.py --check
bash scripts/verify-marketplace.sh
```

Expected: ruff reports no issues twice; pytest reports zero failures; the manifest check exits 0; the verify script prints `FAIL: 0` and "All structural checks passed".

- [ ] **Step 8: Commit the versions**

```bash
git add discover/.claude-plugin/plugin.json discover/.codex-plugin/plugin.json test-integration/.claude-plugin/plugin.json test-integration/.codex-plugin/plugin.json test-api-workflows/.claude-plugin/plugin.json test-api-workflows/.codex-plugin/plugin.json tests/test_report_hooks.py
git commit -m "chore: bump discover 2.0.0, test-integration 1.4.0, test-api-workflows 0.3.0 (#144)"
```

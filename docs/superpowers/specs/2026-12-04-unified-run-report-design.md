# Unified run report (#144) — design

Status: for approval. Human decisions are marked **[Eric]**; agent calls are marked
**[agent]**.

## Intent

After a run, every discovery and planning output exists as JSON or Markdown spread across a
run directory, the target repo's `docs/`, and wherever the integration plan was saved.
Nothing ties them together. The goal is one offline HTML page a human reads top to bottom to
learn what was found: friendly prose by default, with the raw contract data one click away.

The shape and style follow the TMI journeys page Eric supplied
(`https://claude.ai/artifact/Nqo7MamnuAaf4VXxuXh8qY`): a colored top band with a headline,
lede and a figures row; a sticky section nav; a route map of journeys colored by cluster;
journey cards grouped by cluster with expandable details; a findings list; tables for
workflows and plan counts; a "not covered" closing section.

## Goals

- One self-contained HTML file: inline CSS, JS and SVG; no network fetch of any kind
  (system font stack instead of the example's Google Fonts) **[agent]**.
- Covers every output the run produced: stack, docs, personas, access matrix, journeys and
  clusters, topology, dependency synthesis, exposure, resilience, the integration scenario
  set, the chaos plan, `docs/journeys.md`, the Arazzo spec, and the OpenAPI spec it binds
  to.
- Friendly by default **[Eric]**: each section leads with a plain-language summary. Raw
  data (contract JSON, `file:line` evidence, the contract name and JSON pointer it came
  from) sits behind an explicit action: an expandable section or a slide-out drawer.
- Summaries are written by a modest model **[Eric]**, provider-neutral **[Eric]** (see
  Decision 10).
- Cross-links: persona → its journeys and access-matrix row; journey → its cluster, the
  dependencies it reaches (exposure links), its integration and chaos scenarios, its Arazzo
  workflows.
- A missing output renders as "not run", never a failure. An input file the report does
  not recognize is listed, never silently ignored.

## Non-goals

- Replacing the standalone exposure, resilience and chaos-plan HTML pages **[agent]**.
  They stay; the unified report carries their content in its own sections.
- Searching a repo or temp directory for outputs. Inputs are handed in explicitly **[Eric]**.
- Running anything, re-running discovery, or reading the target repository's source.

## Anti-goals

- Prose that claims what the data does not support. Guarded by id checks (Decision 8).
- A report that fails because one optional output is missing or a summary is bad.
- Raw JSON dumped in the main reading flow.

## Approaches considered

- **A. Grow `discover:project-report`.** Least new code, but discover would read
  test-integration and test-api-workflows outputs, reversing the dependency direction.
- **B. Put it in test-integration.** Right direction for discover's outputs, but Arazzo
  belongs to test-api-workflows, and discover's report code cannot be imported by path.
- **C. A new `report` plugin downstream of discover, test-integration and
  test-api-workflows. Chosen [Eric].** Clean direction for every source and one renderer.
  Cost: most up-front work, and `discover:project-report` is retired.

## Decisions

1. **New plugin `report`** **[Eric: C]**, initial version `0.1.0` **[agent]**, with skills
   `report:project` (the renderer) and `report:profile` (Decision 3). It owns the unified
   renderer, the summaries contract and their tests. Category: the builder picks the
   existing category in `scripts/verify-marketplace.sh` that fits, or adds `reporting`.
2. **Retire `discover:project-report`** **[Eric]**.
   - Moves to `report`: the profile-section rendering in `discover/scripts/reportlib/render.py`
     and the contract loading in `inputs.py` (`load_profile`, `_load_contract`, the
     reference diagnostics), restyled; `profile_report.py`; and the tests that exercise
     them (`tests/test_profile_html_report.py`, `tests/test_profile_html_inputs.py`,
     `tests/test_profile_html_cli.py`, and the pinned-digest test in
     `tests/test_reportlib_page.py`).
   - Stays in discover, because `exposure_report.py`, `resilience_report.py` and
     `resiliencelib/render.py` import them: `reportlib/assets.py`, `html.py`, `page.py`,
     `output.py`, `exposure.py`, `inputs.read_artifact` and `ReportInputError`, with
     their tests (`tests/test_reportlib_output.py`, the page-shell tests). Any helper in
     `render.py` that those pages use stays too **[agent]**.
   - The new plugin carries its own small copies of the generic pieces it needs (HTML
     escaping, atomic write, destination checks). Plugins may not import each other's
     scripts, so the duplication is accepted.
   - Update the tests that hard-code `project-report` (`tests/test_shortcut_skills.py`,
     `tests/test_dependency_model_coupling.py`).
   - Removing a skill is a breaking change to discover; its version move is decided by
     Eric when the feature is declared done, per the repo rule.
3. **When it runs: at the end of a run** **[Eric]**. Run-ending skills invoke
   `report:project` by name with the files they produced:
   - `discover:project-profile` **moves to `report:profile`** **[Eric]**: the same chain
     (stack, docs, personas, journeys, access matrix, topology), then `report:project`.
     `/discover:project-profile` is removed.
   - `test-integration:integration-test-plan`, after emission. It now saves the scenario
     set as `<run_dir>/scenarios.json` (Decision 5).
   - `test-integration:chaos-plan`, after the plan is checked.
   - `test-api-workflows:arazzo`, after the spec is written **[agent]**. The `api-workflows`
     shortcut adds no behavior of its own and gets the hook through `arazzo`.
   - The hook in test-integration and test-api-workflows is **optional** **[agent]**: when
     `report:project` is not available, the skill says so and ends as it does today. Those
     plugins' `requirements.json` list the report plugin as optional.
   - A later standalone run takes an explicit list of files (repeatable `--input`) and
     never searches.
4. **Input recognition and validation.**
   - Each input is recognized by file name, then for JSON by its contract's required keys:
     `stack.json`, `docs.json`, `personas.json`, `access-matrix.json`, `journeys.json`,
     `topology.json`, `synthesis.json`, `synthesis.exposure.json` (a synthesis document
     enriched by exposure, validated as synthesis), `exposure.json`, `resilience.json`,
     `scenarios.json`, `chaos-plan.json`, `journeys.md`, and an Arazzo YAML (`*.arazzo.yaml`
     or `arazzo.yaml`), and the OpenAPI spec (`--openapi <file>`, JSON or YAML). Anything
     else is listed as unrecognized.
   - Validation schemas are handed in, never read from another plugin's directory: the
     invoking skill passes each JSON input with the schema its producer publishes
     (`--input <file> --schema <schema>`). This is new; today's `project-report` validates
     against schemas bundled in its own plugin. `report:profile` and the three run-ending
     skills each know their own producers' schema paths via `${CLAUDE_PLUGIN_ROOT}`; for a
     cross-plugin schema the invoking skill is handed the path by the skill that produced
     the file, as the repo's contract rule requires. An input whose schema was not handed
     in is shown but marked "not validated".
   - Supported versions: a default of `("1.0.0",)` plus explicit overrides, as
     `project-report` does today (journeys `1.0.0`/`1.1.0`; synthesis and the discovery
     envelope `1.0.0`/`1.1.0`; scenarios `1.0.0`/`1.1.0`). Anything else is rejected.
   - `journeys.md`: its embedded fenced JSON block is extracted and validated as a
     journeys contract. When both `journeys.json` and `journeys.md` are supplied,
     `journeys.md` wins, because it is the confirmed (gated) version; the report says
     which it used.
5. **Scenario contract 1.1.0** **[Eric]**. `test-integration`'s `scenario.schema.json`
   gains optional `doc_code_conflicts[]` (`requirement_id`, `doc_claim`, `code_evidence`,
   `authority`, `verdict`: `likely_stale_doc | likely_code_defect | undetermined`, as
   `integration-test-plan/SKILL.md` step 6 already defines) and `coverage_gaps[]`
   (journey or requirement id, axis `journey | requirement`, verdict as step 5 defines).
   The worked example and the skill text move with it; 1.0.0 documents stay valid.
6. **Arazzo is read as data, structurally only** **[agent]**. No Arazzo JSON schema is
   bundled. The renderer lists workflows, step counts, happy-path versus failure-path,
   and `dependsOn`. A workflow links to a journey by the leading journey id in its
   `workflowId` (the arazzo skill derives `workflowId` from the journey id); a workflow
   whose prefix matches no journey is listed unlinked. Parsing needs a YAML reader,
   declared in the script's `uv run --script` header.
7. **OpenAPI coverage** **[Eric]**. The OpenAPI spec is an optional input that the
   `arazzo` skill hands in (it knows the path from `.local/openapi/config.yaml`). The
   renderer reads only `paths` and each operation's `operationId`, method and path; it
   never embeds the spec, so a large spec (TMI's is about 75,000 lines) costs only parse
   time. Coverage is computed, not claimed: total = operations in the spec; covered =
   operations named by some Arazzo step's `operationId`; uncovered = the rest. A step whose
   `operationId` is not in the spec is listed as a finding. Each journey card counts the
   operations its workflows use. Without the spec, the coverage figure reads "spec not
   supplied" and the journeys contract's `surface_coverage` text is shown instead.
8. **Summaries contract and id checking** **[Eric: option 2]**.
   - `report/references/contracts/summaries.schema.json`, version 1.0.0, with a worked
     example: top-level `headline` and `lede`; per-section `{ "text", "cites" }`;
     per-journey and per-persona paragraphs; and `findings[]` (`kind`, `title`, `body`,
     `cites`).
   - Cite ids are typed: `journey:<id>`, `persona:<id>`, `cluster:<id>`,
     `scenario:<id>`, `chaos:<id>`, `workflow:<workflowId>`, `requirement:<id>`, and
     dependency ids exactly as the synthesis contract writes them (already typed, e.g.
     `service:postgres-primary`) **[agent]**. Each prefix resolves against one contract
     field; the schema documents the table.
   - The renderer checks every cite. A summary citing an id that does not exist is dropped
     and replaced by a templated sentence; the footer lists each replacement. Numbers in
     prose are not checked.
   - The model writes only this file, from the saved contracts only.
9. **No summaries file is fine.** Without one, every section uses templated sentences; the
   report still renders and says summaries were not generated.
10. **Summarizer dispatch** **[Eric: provider-neutral]**. `report:project` asks the harness
   for a subagent on its smallest fast model tier, naming examples, not requirements
   (Haiku on Claude Code via the subagent model override; GPT Luna; Gemini Hydrogen). It
   hands the subagent the loaded contracts' paths and the summaries schema and receives
   the path of the written file. No new named agent is created **[agent]**. If the
   harness cannot choose a model or dispatch a subagent, the main session writes the
   file. On a schema failure it re-dispatches once with the error, then falls back to no
   summaries. The script never depends on who wrote the file, so tests use recorded
   summaries files.

## Report layout

Sections, in order, each with a summary paragraph first and drill-down behind an action:

1. **Overview**: top band with headline, lede and a figures row (journeys, personas,
   clusters, dependencies, scenarios, Arazzo workflows, operations covered out of total).
2. **Personas and access**: persona cards; the access matrix as a persona × journey grid
   with cells colored by access; doc/code conflicts flagged.
3. **Journeys**: route map (stations = journeys, track = `depends_on`, color = cluster);
   cards grouped by cluster with persona, criticality, rank, dependencies reached,
   scenarios and workflows. Trimmed candidates listed separately with `trim_reason`.
4. **Gaps and disagreements**: the summarizer's `findings[]`, plus `doc_code_conflicts[]`
   and access-matrix conflicts as templated entries.
5. **Stack and topology**: languages, build, components, startup order.
6. **Dependencies and health**: synthesis inventory by category, the dependency graph,
   health conditions.
7. **Exposure and resilience**: which journeys reach which dependencies; resilience
   findings.
8. **Test plans**: integration boundary, scenarios per journey, `coverage_gaps[]`; chaos
   scenarios.
9. **Arazzo workflows**: table of workflows, with steps whose operation the spec lacks.
10. **Not covered and not run**: outputs absent from this run, unrecognized and
    unvalidated inputs, operations no workflow reaches (or `surface_coverage` without the
    spec), replaced summaries.

Raw data: every card and table row has a "Raw data" control opening a drawer with the
record's JSON, its contract name and JSON pointer, and its `file:line` evidence as a list.
On narrow screens the drawer becomes an inline expandable **[agent]**.

## Constraints

- Python 3.11+, run with `uv run --script`; repo conventions (ruff, flat `tests/`, the five
  CI checks).
- Derived artifacts for a new plugin, a moved shortcut and a removed skill (`CLAUDE.md`
  checklist), including `requirements.json` for the new plugin and `docs/ARCHITECTURE.md`.
- No version moves without Eric's say-so, except those decided here (new plugin 0.1.0,
  scenario contract 1.1.0).
- The report embeds contract data verbatim; it is only as secret-safe as its inputs.

## Tests

- Recorded contract fixtures: the worked examples plus one cross-linked set where ids
  agree across every contract.
- Partial runs: discovery only; discovery plus scenarios; only `journeys.md`.
- Unrecognized input listed; input without a schema marked "not validated"; invalid
  recognized input rejected with its path and field.
- Summaries: valid; citing a missing id (replaced, footer lists it); malformed (ignored
  with a note); absent.
- Offline: no `http(s)://` in the `src`/`href` of link, script, img or style elements.
- Cross-links: every linked persona, journey, scenario and workflow anchor exists.
- `journeys.md` precedence over `journeys.json`.
- OpenAPI coverage: JSON and YAML specs; a step naming an operation the spec lacks;
  spec absent.

## Left to the builder

- Exact CSS, colors per cluster, the route-map layout (the example's hand-placed
  positions must be computed; a layered layout over `depends_on` is fine).
- Drawer versus inline expandable on desktop, as long as raw data is never shown by
  default.
- Templated sentence wording.
- Confirming that exposure `dependency_id` values match synthesis ids in practice (the
  exposure schema says they do).

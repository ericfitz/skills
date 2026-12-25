# Dependency HTML report: implementation plan (issue #196)

Spec: `docs/superpowers/specs/2026-12-25-dependency-html-report-design.md`. It holds every rule; this
plan holds the order, the files and the data shape the tasks share. The prototype beside the spec is the
reference for layout and interaction.

Branch: `issue-196-dependency-html-report`. Tasks run in order, one commit or more each. Every task ends
with the five exit criteria in `CLAUDE.md` passing. No version is bumped.

## Task 1: Contract field and run file

- `discover/references/contracts/synthesis.schema.json`: optional `system_summary`, with
  `paragraphs` (1 to 2 non-empty strings) and `evidence` (at least 1 string), no other keys. Add it to
  the example. Check that `tests/schema_check.py` and `validate.py` support the keywords used; if not,
  use only supported ones.
- `discover/skills/synthesize/SKILL.md`: write the field in step 6, by the rules in the spec's
  "Contract change". `contract_version` stays `1.1.0`.
- `scripts/runfiles.py`: a `dependencies.html` row like `resilience.html`, owner
  `discover:dependency-report`; then `uv run scripts/gen_runfiles.py`.
- Tests: the example validates; a summary without evidence is rejected.

## Task 2: Page model

- `discover/scripts/depgraphlib/health.py`: rename `_stands_alone` to `stands_alone`; move the neighbor
  loop of `derive_health` into a function that both `derive_health` and the model call. It returns
  `{item: the node it was reached from}`, so the model can build routes; `derive_health` uses the keys.
  The model drops libraries from it, because their routes come from `package_graph`. Existing health
  tests pass unchanged.
- `discover/scripts/deppagelib/__init__.py`, `model.py`: `build_model(synthesis, resilience, modes) ->
  dict`, pure, returning the shape below.
- `tests/test_dependency_page_model.py`: the spec's "Model" list.

Page data (JSON object). Ids are contract ids. Lists are sorted so that two runs give the same bytes.

```text
system      name (last segment of target), run_id,
            ref ({name, commit} or null), summary (list of paragraphs, empty when absent)
types       six entries in fixed order: id, state (discovered | not-applicable | failed | missing),
            confidence (high | partial | low | null)
parts       id, name, role, evidence
items       id, type, name, stages (subset of build, startup, runtime),
            parts (ids of the parts that rely on it), can_fail,
            needs (item ids: depends_on targets), related (item ids, never parts),
            record (the inventory record, unchanged),
            route (list of ids from a part to the item, or null),
            imports ({shown: first five file:line of the route's part, total}, libraries only),
            lockfiles (list, libraries only),
            protection (null unless can_fail; else five entries in column order, each
                {status: found | partial | unknown | none | na,
                 evidence: list of {kind, text, evidence},
                 low_confidence: every finding the status rests on is low; false when none decided it}),
            other_handling (same entry shape as protection evidence)
part_needs  {part id: [item ids it is directly linked to]}
checks      anchor, subject, kind (presence | bound | upstream_health), limit (string or null), evidence.
            Subjects that are items are listed only when they can fail; a subject that is not an item is
            listed as plain text
startup_checks  number of checks left out because the setting is read at startup
cycles      lists of item ids
findings    {total, low_confidence}: the protection analysis's findings
assumptions type (or null), claim, why, from_protection (true for resilience.json's own)
```

Labels and wording live only in `app.js`, which reads evidence, lifecycle, kind and details from
`record`.

## Task 3: Page and command

- `discover/scripts/deppagelib/vendor/`: `cytoscape` 3.35.1 `dist/cytoscape.min.js` and
  `cytoscape-dagre` 4.1.0 `dist/cytoscape-dagre.min.js` from npm, with the licenses of both and of
  dagre, and `VENDORED.md` (version, source, SHA-256, how to update).
- `discover/scripts/deppagelib/app.js`, `app.css`: ported from the prototype to the page data above,
  with the sample data, `<link>` and `<script src>` tags removed, and the changes in the spec's "The
  page". Rollups live here in one function. A route highlights both kinds of arrow and says "linked to"
  for a related step. An arrow's inspector shows the target item's evidence, labeled as such.
- `discover/scripts/dependency_report.py`: follows `resilience_report.py` for loading, validation, error
  output and writing. No `--open` and no `--title`. Builds the sections and calls
  `reportlib.page.render_page` with the libraries and `app.js` as one script, joined by newlines, with
  the libraries' `sourceMappingURL` lines stripped as the page is built. It does not re-run
  `resilience_check.py`: that script sealed the file.
- `tests/test_dependency_report.py`: the spec's "Page and command" and "Browser" lists. The no-external-URL
  check looks at loading tags and attributes, not at library or license text.

## Task 4: Skills and docs

- `discover/skills/dependency-report/SKILL.md`: `--html` in the usage, the argument hint and a new step
  after the Markdown is published; the "adds no facts" rule covers both contracts.
- `discover/skills/dependency-model/SKILL.md`: accepts `--html` and passes it on.
- `README.md` and `docs/ARCHITECTURE.md`: the flag, the file, the `resilience` to `dependency-report`
  edge (optional, dashed), the skill catalog row and the run file list. Re-render the Mermaid graph.

## Task 5: Real run

Needs a run with a sealed synthesis and resilience analysis. The saved tmi-ux run
(`20261224T003437Z-288067`) has the synthesis only, so `discover:resilience` runs on it first; if the
run has been pruned, a new run is made.

- Generate the report. Check it in light and dark themes at desktop and phone width.
- Time "Open everything" (958 items) and set the shortcut's limit from the result.
- Give Eric the file.

Then `branch-reviewer` and `graybeard` once on the whole branch.

# discover — personas, journey clusters, docs fan-out, access matrix

**Date:** 2026-12-04
**Issues:** #139 (personas), #140 (journey clusters), #141 (docs deep-read fan-out), #142 (access-control matrix)
**Branch:** `feat/personas-clusters-access-matrix`
**Plan:** `docs/superpowers/plans/2026-12-04-personas-clusters-access-matrix.md`

## Problem

Running `discover:journeys` and its prerequisites on a real project showed four gaps:

- Each journey carries a free-text `actor`, and nothing says who the actors are (#139).
- The journey list is flat and capped at 12, so a larger system is both truncated and hard to read (#140).
- `discover:docs` deep-reads 25 documents; most of the record stays in `deferred[]` and journey discovery starves (#141).
- Nothing states which kind of user may perform which journey (#142).

## Human decisions (Eric, 2026-12-04; frozen)

- **Human decision 1 (#139).** A new read-only skill `discover:personas` with its own versioned contract (`personas.schema.json` plus `examples/personas.example.json`). A persona has an id, name, kind (`human` | `automation`), description, use cases and `file:line` evidence; inferred personas are recorded in `assumptions[]`. Automation personas (CI, service accounts, integrations, scheduled jobs, API clients, agents) must be discovered, not only humans. It runs after `discover:docs` and before `discover:journeys`. Journeys reference a persona id, which augments the free-text `actor`; an unknown persona id is rejected by validation, with a test.
- **Human decision 2 (#140).** Clusters live in the journeys contract (id, name, description, member journey ids, rationale and evidence). The 12-candidate cap is removed: every qualifying journey is emitted. A review pass after drafting marks near-duplicate journeys and journeys off the critical path (for example one that only exercises an obscure optional feature) as trimmed, with a reason. Trimmed journeys stay in the contract (`status: kept | trimmed` plus `trim_reason`); they are not deleted. The human gate in `test-integration:integration-test-plan` shows the kept list grouped by cluster, and the human can restore trimmed ones.
- **Human decision 3 (#141).** The `discover:docs` deep-read budget default rises from 25 to 150 and can be overridden by an argument. Deep reading fans out to subagents in batches of about 10 documents; each returns a compact structured extract, or writes it to a file in the run dir, and never document text, so main-session context growth is bounded. Census and ranking stay in the main session. The merge dedupes requirements and vocabulary and preserves evidence. A failed batch goes to `deferred[]` with a reason. Without subagents (Codex): an inline fallback that keeps the 25 budget and reports the gap.
- **Human decision 4 (#142).** A new read-only skill `discover:access-matrix` consumes the personas and journeys contracts, reads authorization code, policy and documentation, and emits its own versioned contract: persona × journey cells, each `allowed`, `denied`, `conditional` (with the condition) or `unknown`, with `file:line` evidence. `unknown` is never rendered as allowed. Cells where documentation and code disagree are flagged. Unknown persona or journey ids are rejected, with a test.
- **Human decision 5 (wiring).** The `discover:project-profile` chain becomes stack → docs → personas → journeys → access-matrix → topology. `discover:project-report` renders personas, journeys grouped by cluster (trimmed shown distinctly) and the matrix table. A missing personas or matrix file degrades the report (it notes the absence) and does not fail it.
- **Human decision 6 (confirmation).** Personas are confirmed at the same gate as journeys in `test-integration:integration-test-plan` and persisted in the same `docs/journeys.md` JSON block, alongside the clustered journeys. Every consumer of `docs/journeys.md` and of the journeys contract keeps working, including against older `docs/journeys.md` files that have no personas or clusters.
- **Human decision 7 (versions).** No plugin or contract version moves. `journeys` stays `1.0.0`; the two new contracts start at `1.0.0`.

## Open design choices made by the architect

These were not covered by the decisions above. Each takes the most conservative option; Eric can overrule any of them before or during implementation.

- **Architect choice 1: additive journeys schema.** `actor` stays required and every new field (`persona_id`, `status`, `trim_reason`, `clusters`, embedded `personas`) is optional in the schema, because `contract_version` cannot move and older `1.0.0` files must still validate. The stricter rules for new output are enforced by the reference validator, not by the schema (see "Validation").
- **Architect choice 2: what the confirmed block holds.** The JSON block in `docs/journeys.md` holds only confirmed journeys (kept, plus any the human restored), all with `status: "kept"`. Journeys left trimmed at the gate are listed in a prose "Trimmed journeys" section (id, name, reason) and are not in the block. Reason: `docs/journeys.md` is "the confirmed journey set", and an installed older version of a consuming plugin that knows nothing about `status` would otherwise treat a trimmed journey as confirmed. Readers still skip `status: "trimmed"` defensively, so flipping this later (keeping trimmed entries in the block) is a prose change in one skill.
- **Architect choice 3: file hand-off for large contracts.** `docs`, `personas`, `journeys` and `access-matrix` follow the `stack`/`topology` output rule: handed a run dir, the skill saves `<run_dir>/<name>.json` and replies with the path and a summary instead of the JSON. A 150-document docs contract, an uncapped journey list and a persona × journey matrix are too large to pass through a conversation. Consumers accept a contract or a path to one.
- **Architect choice 4: where docs runs.** The fan-out needs a session that can dispatch subagents, so `discover:docs` must be invoked in the main session by `integration-test-plan` (Phase 2) and `project-profile`. Invoked inside a subagent it takes the no-subagent fallback (25 documents) and says so. The fallback is keyed on capability ("no Task tool"), the house wording, not on the harness name.
- **Architect choice 5: batch readers are `general-purpose` subagents with a prompt reference file,** the `localization:backfill` pattern, not a bundled tool-restricted agent like `cats-run`. A reader may need whatever capability the session has for an external source.
- **Architect choice 6: a deterministic script (`docs_fanout.py`) plans the batches and merges the extracts.** The issue requires the failed-batch path to be tested, and only Python can be tested here. The script also keeps extract text out of the main session.
- **Architect choice 7: matrix coverage and conflicts.** The matrix has exactly one cell for every persona × kept journey; trimmed journeys get no cells. A missing cell cannot occur in a valid contract and renders as unknown if it does. When documentation and code disagree, `access` records what the code enforces and `doc_code_conflict` records both readings; the skill does not adjudicate which is right.
- **Architect choice 8: enforcement on the confirmed block.** `test-integration` may not call `discover/scripts/validate.py` by path. The gate applies a prose self-check before writing, and the deterministic check runs where `discover` reads the file (`exposurelib/journeys.py`).
- **Orchestrator choice (2026-12-04, from task review): journeys adds a persona for an actor that matches none, saves it back to personas.json, and re-validates.** `validate.py` also runs the persona rules on a `--personas` file in the journeys and access-matrix modes.
- **Architect choice 9: `integration-test-plan` runs personas inside the journeys subagent** (personas, then journeys) and does not run the access matrix. Decision 5 puts the matrix in the `project-profile` chain only.
- **Architect choice 10: one journey-filter wording change.** `journey-sources.md` excludes "an internal cron task with no actor". A scheduled job can now be an automation persona, so the bullet is narrowed to jobs with no observable outcome anyone waits on.

## Build or adopt

The id-reference checks and the extract merge are small and specific to these contracts. A general JSON Schema library cannot express cross-file id references, and `discover/scripts/validate.py` is deliberately stdlib-only so the plugin ships with no dependencies. Recommendation: build, by extending the existing validator.

## Contracts

All three are profile-origin schemas under `discover/references/contracts/`, listed in `tests/discover_origins.py` (`PROFILE_SCHEMAS`). Objects stay open (no `additionalProperties: false`), like the other profile contracts.

### `personas` (new; `personas.schema.json`, `examples/personas.example.json`)

Top level, all required: `contract_version` (string), `personas[]`, `assumptions[]`, `sources_read[]` (strings).

| `personas[]` field | Type | Required | Meaning |
|---|---|---|---|
| `id` | string | yes | `P1`, `P2`, …; unique |
| `name` | string | yes | The project's own word for this kind of user |
| `kind` | `human` \| `automation` | yes | |
| `description` | string | yes | Who or what it is and how it reaches the system |
| `use_cases[]` | `{summary: string, evidence: string[]}` | yes | What it uses the system for |
| `evidence[]` | string[] (`file:line`) | yes | May be empty only when `user_supplied` or covered by an assumption |
| `roles[]` | string[] | no | Role or permission identifiers in code that map to it |
| `authentication` | string \| null | no | How it authenticates (session, API key, workload identity) |
| `user_supplied` | boolean | no | Set on a persona a human added at the gate |

`assumptions[]`: `{claim, why_unconfirmed}` required (the `topology` shape), plus optional `persona_ids[]`.

### `journeys` (changed, additive; stays `1.0.0`)

New optional fields on each `candidates[]` entry:

| Field | Type | Meaning |
|---|---|---|
| `persona_id` | string | The primary persona. `actor` stays required and carries that persona's name |
| `status` | `kept` \| `trimmed` | Absent means `kept` |
| `trim_reason` | string \| null | Non-empty exactly when `status` is `trimmed` |
| `user_supplied` | boolean | Already written by the gate; now declared |

New optional top-level fields:

- `clusters[]`: `{id, name, description, journey_ids[] (at least one), rationale, evidence[]}`, all required. `rationale` says what the members share (a resource, a route prefix, domain vocabulary from the docs contract).
- `personas`: an object holding a whole personas contract. Only the confirmed block in `docs/journeys.md` carries it; `discover:journeys` never emits it. The schema declares it as `{"type": "object"}`; `validate.py` validates its content against `personas.schema.json` (no `$ref`, because neither `reportlib/inputs.py` nor the schema tests resolve one).

`rank` is a dense ordering over all candidates, kept and trimmed; trimming never renumbers. `surface_coverage` is computed over kept journeys.

The schema file must not contain the substring `test` (pinned by `tests/test_profile_contracts.py`).

### `access-matrix` (new; `access-matrix.schema.json`, `examples/access-matrix.example.json`)

Top level, all required: `contract_version`, `cells[]`, `assumptions[]`, `sources_read[]`.

| `cells[]` field | Type | Required | Meaning |
|---|---|---|---|
| `persona_id` | string | yes | Row |
| `journey_id` | string | yes | Column; a kept journey |
| `access` | `allowed` \| `denied` \| `conditional` \| `unknown` | yes | |
| `condition` | string \| null | yes | Non-empty exactly when `access` is `conditional` |
| `basis` | `code` \| `docs` \| `code_and_docs` \| `none` | yes | Where the verdict comes from; `none` exactly when `unknown` |
| `evidence[]` | string[] (`file:line`) | yes | Code, policy and configuration |
| `doc_evidence[]` | string[] | yes | `file:line` in a document, or `<corpus_id>#<anchor>` from the docs contract |
| `doc_code_conflict` | object \| null | yes | `{docs_say, code_says, note}`; the two readings are each `allowed`, `denied` or `conditional` |
| `note` | string \| null | no | |

`assumptions[]`: `{claim, why_unconfirmed}` required, optional `persona_id` and `journey_id`. An inference that falls short of evidence makes the cell `unknown` and adds an assumption; it never makes the cell `allowed`.

## Validation

Schema validation stays in `discover/scripts/validate.py`. Id-reference and consistency checks live in a new stdlib module beside it, `discover/scripts/contractrefs.py`: pure functions that take parsed JSON and return a list of error strings, and never raise on a malformed shape (a wrong type is one more error string). Three callers use them:

| Caller | Mode | On an error |
|---|---|---|
| `validate.py <contract> <file> [--personas <file>] [--journeys <file>]` | Producer check; each skill runs it last | Exit 1, `{"errors": [...]}` on stderr |
| `reportlib/inputs.py` | Report | A diagnostic in "Gaps and assumptions"; the report is still written |
| `exposurelib/journeys.py` | Reading `docs/journeys.md` or a `--journeys` file | `JourneyInputError` |

### Rules

**Personas** (`persona_errors(personas)`):

1. Persona ids are unique.
2. A persona with empty `evidence` must have `user_supplied: true` or be named in an `assumptions[].persona_ids`.
3. Every id in `assumptions[].persona_ids` resolves.

**Journeys** (`journey_errors(journeys, personas=None)`). Personas are "in scope" when the argument is given or the document embeds `personas`; a document with personas in scope is a current-shape document.

1. Journey ids are unique.
2. `status`, when present, is `kept` or `trimmed`; `trim_reason` is a non-empty string exactly when the status is `trimmed`.
3. A kept journey does not list a trimmed journey in `depends_on`. (A dangling `depends_on` id stays a report diagnostic, as today.)
4. When `clusters` is present: cluster ids are unique, every member id is a candidate id, and every candidate, kept or trimmed, is in exactly one cluster.
5. With personas in scope: `clusters` must be present, every candidate has a `persona_id`, and each resolves. The embedded personas object also passes the persona rules.
6. Without personas in scope, `persona_id` values are not checked by the function. The `validate.py` CLI turns that case into an error (`persona_id present but no personas contract in scope; pass --personas`), because a producer check that cannot verify an id must not pass.

**Access matrix** (`matrix_errors(matrix, personas, journeys)`; the report passes `personas=None` for a matrix saved without `personas.json`, which skips persona resolution and the coverage half of rule 2 and nothing else):

1. Every `persona_id` resolves; every `journey_id` resolves to a kept journey.
2. Each (persona, journey) pair appears once, and every persona × kept journey pair has a cell.
3. `condition` is non-empty exactly when `access` is `conditional`.
4. `basis` agrees with the evidence: `code` needs `evidence`, `docs` needs `doc_evidence`, `code_and_docs` needs both, `none` exactly when `access` is `unknown`.
5. A non-null `doc_code_conflict` needs `basis: code_and_docs`, two different readings, and `access` equal to `code_says`.
6. Assumption ids, where given, resolve.

### `validate.py` command line

    validate.py <contract-name> <file.json> [--personas <file.json>] [--journeys <file.json>]

- `personas`: schema, then persona rules. Neither flag is accepted.
- `journeys`: schema; the embedded `personas`, if present, against the personas schema (paths under `$.personas`); then journey rules. `--personas` is optional; giving it for a document that also embeds personas is a usage error.
- `access-matrix`: both flags are required. The two supplied files are schema-validated first (errors prefixed `--personas: ` or `--journeys: `), then the matrix rules run.
- Any other contract: unchanged; a flag is a usage error.
- Exit codes are unchanged: 0 valid, 1 invalid, 2 usage or read error with one `{"error": ...}` object on stderr.

## Skill procedures

### `discover:personas` (new)

Input: the `stack` and `docs` contracts (invokes `discover:stack`, then `discover:docs`, when standalone). Reference: `discover/references/persona-sources.md`.

1. Collect named actors from the docs contract: `requirements[].actors`, `journey_evidence[].actor`, `glossary[]`.
2. Mine the code for human personas: role and permission definitions, authorization middleware and guards, route groups, UI areas, CLI commands.
3. Mine for automation personas, as a separate pass that may not be skipped: CI workflows, service accounts and workload identities, webhook and integration handlers, scheduled jobs, API-client and SDK credentials (API keys, client-credential grants), agents and bots.
4. Merge names that mean one persona; name each in the project's vocabulary; assign `P1…`.
5. Attach `file:line` evidence and use cases. A persona inferred without direct evidence stays in `personas[]` with an `assumptions[]` entry naming it.
6. Save and validate (`validate.py personas <file>`), fix until exit 0, then reply with the summary: counts by kind, and the personas it is least sure of.

Rules: read-only; never record a credential value, only that one is referenced and where; never mention a consumer plugin.

### `discover:journeys` (changed)

Input adds the `personas` contract (standalone: invokes `discover:personas` after `discover:docs`).

1. Draft candidates as today, from every source in `journey-sources.md`, including each persona's `use_cases[]`. Every candidate gets `persona_id` and `actor` (that persona's name).
2. Evidence, ranking and `depends_on` as today. **No cap:** every qualifying journey is emitted.
3. **Cluster.** Group all candidates into clusters by shared resource, route prefix or docs-contract vocabulary. Every candidate is in exactly one cluster; each cluster carries its rationale and evidence.
4. **Review pass.** Re-read the draft list and mark as `trimmed`, with a `trim_reason`: near-duplicates (the reason names the journey it duplicates) and journeys off the critical path. Never trim a journey another kept journey depends on. Everything else is `kept`. Nothing is deleted.
5. `surface_coverage` over kept journeys.
6. Save and validate (`validate.py journeys <file> --personas <personas file>`), fix until exit 0, then reply with the summary: kept and trimmed counts, clusters, and the least certain candidates.

### `discover:docs` (changed)

Usage: `/discover:docs [path] [--budget N]` (default 150).

Steps 1 to 4 (resolve sources, record unavailable ones, census, rank) are unchanged and stay in the main session. Then:

5. Create a work dir: `mkdir -p "<run_dir>/work/docs"`, then `mktemp -d "<run_dir>/work/docs/fanout-XXXXXX"` (the run dir is the one handed in, else a fresh `mktemp -d` outside the target repo). Write the ranked candidate list to `<work_dir>/ranked.json`.
6. `docs_fanout.py plan --ranked <work_dir>/ranked.json --work-dir <work_dir> [--budget N]` assigns corpus ids, cuts the top `N` into batches of 10, writes `plan.json` and one `batch-<id>.json` manifest per batch, and puts everything below the line in the plan's deferred list.
7. Dispatch one `general-purpose` subagent per batch, at most five at a time, each told to follow `references/docs-batch-reader.md` with its manifest path. A reader reads its documents, writes `<work_dir>/extract-<id>.json`, and replies with one status line. It never returns document text and never reads source code.
8. `docs_fanout.py merge --work-dir <work_dir> --out <run_dir>/docs.json --root <path>` builds the contract and prints a one-line JSON summary. The main session reads the summary, not the extracts.
9. Reply with the contract path and the summary: documents read out of found, failed batches, anything unreachable.

**No-subagent fallback.** If the harness cannot dispatch subagents (no Task tool; this includes running as a subagent), deep-read inline down to a 25-document budget exactly as before, give each document below the line `why_deferred: "below the 25-document inline read budget (no subagent dispatch available)"`, set `coverage_confidence` no higher than `partial` when anything was deferred, and say in the summary that the 150 budget needs subagent dispatch.

**Merge rules** (`docs_fanout.py merge`):

- `corpus[]`: one entry per document a reader reports as `full` or `skimmed`, with the plan's id, locator, title and `last_modified`, and the reader's `authority` and corrected `doc_type`.
- `requirements[]`: duplicates are requirements with the same normalized statement (case-folded, whitespace collapsed, trailing punctuation dropped) and the same `modality`. A merged requirement keeps the highest-ranked document's statement and `staleness`, the union of `source_refs`, `actors`, `acceptance_criteria` and `preconditions_stated` in first-seen order, and the highest `confidence`. Ids `R1…` are assigned after merging, in rank order of first appearance.
- `glossary[]`: duplicates share a case-folded term. The highest-ranked definition wins and `source_refs` are unioned; a differing definition adds an `open_questions[]` line naming the term and both documents.
- `journey_evidence[]`, `domain_invariants[]`, `open_questions[]`: concatenated in rank order; exact duplicates (after the same normalization) merge, unioning `source_refs`.
- `deferred[]`: documents below the budget, every document of a failed batch (`batch <id>: <reason>`), and each document a reader could not read or did not report.
- `coverage_confidence`: `low` when the corpus is empty, `partial` when `deferred[]` or `unavailable_sources[]` is non-empty, else `high`.
- A batch fails as a whole when its extract is missing, is not JSON, does not echo the plan's `plan_id` and its own `batch_id`, reports `status: failed`, is structurally invalid, or cites a corpus id outside its batch. A failed batch is a reported gap, not an error: `merge` still exits 0.

### `discover:access-matrix` (new)

Input: the `personas` and `journeys` contracts, plus `stack` and `docs` (standalone: invokes the four producers by name). Reference: `discover/references/access-sources.md`.

1. Find where authorization is decided: middleware, guards, decorators and annotations, policy files (OPA, Casbin, IAM, Kubernetes RBAC), role tables, gateway configuration, row-level security. Record them in `sources_read`.
2. For each kept journey, locate the check on its entry point and the roles or conditions it tests; map those to personas through each persona's `roles[]` and evidence.
3. Collect what the documentation says about who may do what, from the docs contract's requirements.
4. Fill one cell per persona × kept journey, working cluster by cluster. The absence of a check is not `allowed`: a cell is `allowed` on code evidence only when the code shows the grant (a role check that passes, or a route demonstrably registered outside the authentication middleware). Anything inferred is `unknown` plus an assumption.
5. Where documentation and code disagree, record `doc_code_conflict` with both readings; do not adjudicate.
6. Save and validate (`validate.py access-matrix <file> --personas <file> --journeys <file>`), fix until exit 0, then reply with the summary: counts per `access` value, conflicts, and the share of `unknown`.

Rules: read-only; nothing is executed and no endpoint is called; never record a credential value.

## Wiring

**`discover:project-profile`.** Steps become stack, docs, personas, journeys, access-matrix, topology, project-report. Each discovery skill is handed the artifact directory as its run dir and saves `<name>.json` there (`personas.json`, `journeys.json`, `access-matrix.json`). The final message still says the journeys are unconfirmed candidates.

**`test-integration:integration-test-plan`.**

- Phase 0 preflight also checks `discover:personas`.
- Phase 1 creates a run dir with `mktemp -d` outside the repo and hands it to every discovery phase.
- Phase 2 invokes `discover:docs` in the main session, so the fan-out can dispatch.
- Phase 3: the journeys subagent invokes `discover:personas`, then `discover:journeys` with the personas contract, and returns both.
- Phase 5 presents five lists: personas (human and automation; approve, edit, remove, add); kept journeys grouped by cluster, followed by the trimmed journeys with their reasons and an offer to restore any; unmapped requirements; unavailable sources; deferred documents. Removing a persona means reassigning or removing its journeys. A persona added at the gate carries `evidence: []` and `user_supplied: true`.
- Before writing, the gate self-checks the confirmed set: every journey names a confirmed persona, sits in exactly one cluster, and depends only on confirmed journeys; empty clusters are dropped.
- `docs/journeys.md` then holds: the generation header; a "Personas" section; one section per cluster with its confirmed journeys; a "Trimmed journeys" section; and exactly one fenced `json` block at the end, in the journeys contract shape with `clusters` and the embedded confirmed `personas` contract (Architect choice 2).
- Phase 6 expands kept, confirmed journeys only.

**Consumers of the journeys contract and `docs/journeys.md`:**

| Consumer | Reads | Change | Test |
|---|---|---|---|
| `discover/scripts/exposurelib/journeys.py` | `candidates[]` from the last `json` block, or a `--journeys` file | Skips `status: trimmed`; rejects an unknown `status`; raises on a reference error; an older file with none of the new fields reads exactly as before | `tests/test_exposure_inputs.py` |
| `discover:exposure` skill | The loader's output | One sentence: trimmed journeys are not analyzed | — |
| `discover/scripts/reportlib` | `journeys.json`, optional `personas.json`, `access-matrix.json` | See "Report rendering" | `tests/test_profile_html_*.py` |
| `test-api-workflows:arazzo`, `arazzo-authoring.md` | The JSON block (prose fallback) | One workflow per kept journey; skips `trimmed`; groups its gate table by cluster when clusters exist; says an older doc without personas or clusters is read as before | `tests/test_openapi_coupling.py` |
| `test-integration:integration-test-plan` | The contracts | As above | `tests/test_itest_coupling.py` |
| `test-integration:chaos-plan`, `chaoslib` | The `exposure` contract only | None (verified: no direct read of `candidates`) | — |
| `test-integration:state` | Nothing from journeys | None | — |
| `tests/discover_origins.py` | Origin lists | Two schemas and two skills added to the profile lists | `tests/test_discover_origins.py` |

## Report rendering

`discover/scripts/reportlib/inputs.py`: `stack`, `docs`, `journeys` and `topology` stay required. `personas.json` and `access-matrix.json` are optional: when the file is absent the bundle records the name in a new `absent` list; when present it is schema-validated and version-checked like the others, and an invalid one fails the report (exit 2). Reference problems found by `contractrefs` are diagnostics.

`reportlib/render.py` sections, in order: Overview, Stack and build, Documentation and requirements, **Personas**, Candidate journeys, **Access matrix**, Deployment, Gaps and assumptions, Evidence and supplied artifacts.

- **Personas.** Two tables, human and automation (name, description, use-case count), with record details (use cases, roles, authentication) and an Evidence link per row. Absent file: one sentence saying personas were not supplied.
- **Candidate journeys.** With `clusters`: one group per cluster in contract order (name, description, rationale, Evidence link) holding a table of its kept journeys; an "Unclustered" group for kept journeys in no cluster; then a collapsed "Trimmed journeys (n)" table with a `trim_reason` column, each row marked `data-status="trimmed"` and labeled "trimmed" in text. Without `clusters`: the flat table as today, plus the trimmed table when any exist. The persona column shows the persona's name when `personas.json` resolves the id, else the id, else `actor`. The dependency graph and the edge table cover kept journeys only (a trimmed journey's `depends_on` appears in its record details); the "unconfirmed candidates" wording stays. The Overview card counts kept journeys and adds the trimmed count when non-zero.
- **Access matrix.** One table per cluster (one table when there are no clusters): rows are personas, columns are that cluster's kept journeys. Each cell shows its verdict as text and carries `data-access`: `allowed`, `denied`, `conditional: <condition>`, `unknown`; `basis: docs` adds "(documented only)"; a conflict adds "docs and code disagree" with both readings; each cell has an Evidence link. A pair with no cell renders as `unknown (no cell recorded)`. `unknown` never shares the label or the style of `allowed`. Without `personas.json`, rows are the persona ids found in the cells. Absent file: one sentence saying the matrix was not supplied.
- **Gaps and assumptions.** Adds "Optional contracts not supplied" (from `absent`), persona assumptions and matrix assumptions.

`profile_report.py` adds the two optional files to its input list only when they exist. The `project-report` skill text states the two optional files and the degradation.

## State

| Stateful thing | Second run | Overlapping runs | Leftovers of a failed run |
|---|---|---|---|
| Fan-out work dir `<run_dir>/work/docs/fanout-XXXXXX` | A new `mktemp -d` directory every run; the earlier one is neither read nor removed | Distinct directories, so nothing is shared | Never read: `plan` refuses a work dir that already holds `plan.json`, a `batch-*.json` or an `extract-*.json` (exit 2, naming the files), and `merge` accepts only extracts that echo the current plan's random `plan_id` |
| `<run_dir>/docs.json` | Replaced whole by an atomic write (temp file, `os.replace`) | Last writer wins; the file is always complete. Two docs runs in one run dir are not a supported way to work | Absent or the previous complete file; a merge that fails writes nothing |
| `<run_dir>/personas.json`, `journeys.json`, `access-matrix.json` | Overwritten by the skill | Not supported in one run dir; `project-profile` always creates a fresh one | A draft that failed validation may remain; the skill rewrites it until `validate.py` exits 0 and reports the path only then |
| `docs/journeys.md` | Existing rule: summarize the change and ask before overwriting. An older file is upgraded by that overwrite, never edited in place | One human gate at a time | Written once, after the gate; no partial state |
| `validate.py`, `contractrefs.py` | Stateless | Stateless | Stateless |

Nothing is written under the target repository except `docs/journeys.md`, as today. `merge` refuses an `--out` inside `--root`. Work dirs are left in the temp run dir for diagnosis; nothing deletes them.

## Derived artifacts

- `scripts/verify-marketplace.sh`: the discover `PLUGINS` entry becomes `access-matrix,config,dependency-model,dependency-report,docs,exposure,journeys,network,package,personas,platform,project-profile,project-report,resilience,security,service,stack,synthesize,topology`; the `SCRIPTS` array gains `discover/scripts/docs_fanout.py`.
- `discover/.claude-plugin/plugin.json` and the discover entry of `.claude-plugin/marketplace.json`: description text names personas and the access matrix (no `version` change); then `uv run scripts/gen_codex_manifests.py`.
- `README.md`: `access-matrix` and `personas` bullets under `### discover`, the `project-profile`, `docs` and `journeys` bullets, and the "project skills" sentence. The plugin count does not change.
- `docs/ARCHITECTURE.md`: nodes `personas` and `access-matrix`, their edges, catalog rows, the changed `docs`, `journeys`, `project-report`, `project-profile` and `integration-test-plan` rows, the core-chain paragraph and the entry-point row; the Mermaid graph is re-rendered with `mmdc`.
- `discover/requirements.json`: the `uv` entry's `why` names the new script users. No new tool.
- `tests/discover_origins.py`: `PROFILE_SKILLS` and `PROFILE_SCHEMAS`. `tests/test_shortcut_skills.py`: the pinned chain. `tests/test_reportlib_page.py`: the pinned digest of the example report, which moves whenever a rendered example or the renderer changes.

## Non-goals

- No version bump anywhere.
- `integration-test-plan` does not run or consume the access matrix; turning denied cells into negative tests is later work.
- `discover:access-matrix` does not read `docs/journeys.md`; a matrix over the confirmed set is later work.
- No fan-out for `discover:journeys` or `discover:access-matrix`.
- No retry of a failed batch; it is deferred with its reason.
- Dangling `depends_on` ids stay report diagnostics; this change does not make them validation errors.

# Personas, Journey Clusters, Docs Fan-out and Access Matrix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement issues #139 (personas), #140 (journey clusters and the trim review), #141 (docs deep-read fan-out) and #142 (access-control matrix) in the `discover` plugin, and wire them into `project-profile`, `project-report`, `test-integration:integration-test-plan` and `test-api-workflows:arazzo`.

**Architecture:** Two new read-only skills (`discover:personas`, `discover:access-matrix`) with their own contracts; additive fields on the `journeys` contract; one stdlib module (`contractrefs.py`) holding every id-reference rule, called by `validate.py`, the report loader and the exposure journey reader; one stdlib script (`docs_fanout.py`) that plans reader batches and merges their extracts. Skill behavior is SKILL.md prose; everything deterministic is Python with tests.

**Tech Stack:** Python >= 3.11 stdlib only, run with `uv run`; pytest; ruff. No new dependency and no new CLI tool.

**Spec:** `docs/superpowers/specs/2026-12-04-personas-clusters-access-matrix-design.md`. Read it before any task. Where this plan and the spec differ, stop and report; do not pick one.

## Global Constraints

- **No version moves.** Do not change `version` in any `plugin.json` or in `.claude-plugin/marketplace.json`, and do not change any existing `contract_version`. The two new contracts use `"1.0.0"`.
- Work on branch `feat/personas-clusters-access-matrix` (already checked out). No pull request, no merge, no push.
- This is a non-package uv project: run everything with `uv run`; never call `python`, `pytest` or `ruff` directly. Search with `rg` and always give a path.
- Every CLI failure in `discover/scripts` is exactly one `{"error": "..."}` JSON object on stderr and exit 2, with no traceback. `validate.py` alone also uses exit 1 with one `{"errors": [...]}` object.
- Scripts write nothing under the analyzed repository.
- Reject unrecognized inputs, states and enum values by default, with a test.
- No secret values anywhere: a skill records that a credential is referenced, its name and where it is read.
- Tests live in the flat `tests/` directory. Test modules put `discover/scripts` on `sys.path` the way `tests/test_exposure_inputs.py` lines 9 to 11 do.
- American English. Stage only the files a task names; never `git add -A`. `HANDOFF.md` is untracked and stays untracked. End each commit message with the attribution lines your dispatch gives you.
- A task that cannot be completed as written stops and reports. It does not weaken a test, widen a rule or edit a file the task does not name.

## Done gate

Per task: the task's focused tests, then

```bash
uv run ruff check .
uv run ruff format --check .
```

and, when the task touches any `SKILL.md`, `scripts/verify-marketplace.sh`, a manifest or `README.md`:

```bash
uv run scripts/gen_codex_manifests.py --check
bash scripts/verify-marketplace.sh
```

Whole branch (Task 10), all five from `CLAUDE.md`, each result shown in the report:

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run scripts/gen_codex_manifests.py --check
bash scripts/verify-marketplace.sh
```

The full pytest run takes about three minutes; start it in the background and wait for it.

## Pinned tests that constrain the prose (read before editing a SKILL.md)

| Test | Constraint |
|---|---|
| `tests/test_profile_contracts.py` | `journeys.schema.json` must not contain the substring `test` anywhere (so not "latest" either). Every profile schema requires `contract_version` and has an example that validates |
| `tests/test_itest_coupling.py` | No profile skill's SKILL.md (`tests/discover_origins.py` `PROFILE_SKILLS`) may contain the string `test-integration`. In `integration-test-plan/SKILL.md` the first `docs/journeys.md` must come after the first `phase 5` (case-insensitive), and the phrases `subagents cannot ask`, `gate prep`, `cross-cutting`, `user_supplied`, `overwrit`, `doc_code_conflicts`, `issues:create-issue` and `no new issue-creation mechanism` must stay |
| `tests/test_dependency_model_coupling.py` | No profile skill may contain the phrase `dependency-model`, or `discover:` followed by a dependency skill name (`config`, `dependency-report`, `network`, `package`, `platform`, `security`, `service`, `synthesize`). Naming `validate.py` or `docs_fanout.py` is fine |
| `tests/test_discover_origins.py` | Every schema under `discover/references/contracts/` and every directory under `discover/skills/` is in exactly one origin list |
| `tests/test_shortcut_skills.py` | The order in which backticked `discover:<skill>` tokens first appear in `project-profile/SKILL.md` is the pinned chain; the phrase `` `discover:topology` with `[path]` and the stack contract `` must stay |
| `tests/test_plugin_structure.py` | Every `${CLAUDE_PLUGIN_ROOT}/...` path in a SKILL.md exists; frontmatter is strict YAML with `name` equal to the directory |
| `tests/test_reportlib_page.py` | `PINNED_PROFILE_SHA256` is the SHA-256 of the report rendered from the `stack`, `docs`, `journeys` and `topology` examples. Any change to one of those examples or to the renderer changes it. Tasks 1, 5 and 6 re-pin it, and no other task may |

**Re-pinning the report digest** (only in a step that says so, after the task's other tests pass): print the new value with

```bash
uv run python -c "import sys, hashlib; sys.path.insert(0, 'tests'); import test_reportlib_page as t; print(hashlib.sha256(t.render_report(t._example_bundle()).encode()).hexdigest())"
```

and put it in `PINNED_PROFILE_SHA256`. State the old and new values in the task report.

## File structure

| File | Task | Purpose |
|---|---|---|
| `discover/references/contracts/personas.schema.json`, `examples/personas.example.json` | 1 | New contract |
| `discover/references/contracts/access-matrix.schema.json`, `examples/access-matrix.example.json` | 1 | New contract |
| `discover/references/contracts/journeys.schema.json`, `examples/journeys.example.json` | 1 | Additive fields |
| `discover/scripts/contractrefs.py` | 2 | Id-reference and consistency rules |
| `discover/scripts/validate.py` | 2 | `--personas`, `--journeys`, reference checks |
| `discover/scripts/exposurelib/journeys.py` | 3 | Skip trimmed, reject bad status, reference check |
| `discover/scripts/docs_fanout.py` | 4 | `plan` and `merge` |
| `discover/skills/docs/SKILL.md`, `discover/references/doc-sources.md`, `discover/references/docs-batch-reader.md` | 5 | Fan-out procedure |
| `discover/scripts/reportlib/inputs.py`, `render.py`, `assets.py`, `discover/scripts/profile_report.py`, `discover/skills/project-report/SKILL.md` | 6 | Report |
| `discover/skills/personas/SKILL.md`, `discover/references/persona-sources.md`, `discover/skills/journeys/SKILL.md`, `discover/references/journey-sources.md` | 7 | Personas skill, journeys changes |
| `discover/skills/access-matrix/SKILL.md`, `discover/references/access-sources.md` | 8 | Access-matrix skill |
| `discover/skills/project-profile/SKILL.md`, `test-integration/skills/integration-test-plan/SKILL.md`, `test-api-workflows/skills/arazzo/SKILL.md`, `test-api-workflows/references/arazzo-authoring.md`, `discover/skills/exposure/SKILL.md` | 9 | Wiring |
| `docs/ARCHITECTURE.md`, `README.md`, manifests, `discover/requirements.json` | 10 | Derived artifacts and final gate |

Task order is the dependency order. Tasks 3, 4 and 5 do not depend on each other, but run them in numeric order because they share the per-task gate.

---

### Task 1: Contract schemas, examples and origin lists

**Files:**
- Create: `discover/references/contracts/personas.schema.json`, `discover/references/contracts/access-matrix.schema.json`, `discover/references/contracts/examples/personas.example.json`, `discover/references/contracts/examples/access-matrix.example.json`
- Modify: `discover/references/contracts/journeys.schema.json`, `discover/references/contracts/examples/journeys.example.json`, `tests/discover_origins.py`, `tests/test_profile_html_inputs.py`, `tests/test_profile_html_report.py`, `tests/test_reportlib_page.py`
- Test: `tests/test_personas_matrix_contracts.py` (new)

**`personas.schema.json`** (write exactly this):

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "discover:personas contract",
  "type": "object",
  "required": ["contract_version", "personas", "assumptions", "sources_read"],
  "properties": {
    "contract_version": { "type": "string" },
    "personas": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["id", "name", "kind", "description", "use_cases", "evidence"],
        "properties": {
          "id": { "type": "string" },
          "name": { "type": "string" },
          "kind": { "enum": ["human", "automation"] },
          "description": { "type": "string" },
          "use_cases": {
            "type": "array",
            "items": {
              "type": "object",
              "required": ["summary", "evidence"],
              "properties": {
                "summary": { "type": "string" },
                "evidence": { "type": "array", "items": { "type": "string" } }
              }
            }
          },
          "evidence": { "type": "array", "items": { "type": "string" } },
          "roles": { "type": "array", "items": { "type": "string" } },
          "authentication": { "type": ["string", "null"] },
          "user_supplied": { "type": "boolean" }
        }
      }
    },
    "assumptions": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["claim", "why_unconfirmed"],
        "properties": {
          "claim": { "type": "string" },
          "why_unconfirmed": { "type": "string" },
          "persona_ids": { "type": "array", "items": { "type": "string" } }
        }
      }
    },
    "sources_read": { "type": "array", "items": { "type": "string" } }
  }
}
```

**`access-matrix.schema.json`** (write exactly this):

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "discover:access-matrix contract",
  "type": "object",
  "required": ["contract_version", "cells", "assumptions", "sources_read"],
  "properties": {
    "contract_version": { "type": "string" },
    "cells": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["persona_id", "journey_id", "access", "condition", "basis",
                     "evidence", "doc_evidence", "doc_code_conflict"],
        "properties": {
          "persona_id": { "type": "string" },
          "journey_id": { "type": "string" },
          "access": { "enum": ["allowed", "denied", "conditional", "unknown"] },
          "condition": { "type": ["string", "null"] },
          "basis": { "enum": ["code", "docs", "code_and_docs", "none"] },
          "evidence": { "type": "array", "items": { "type": "string" } },
          "doc_evidence": { "type": "array", "items": { "type": "string" } },
          "doc_code_conflict": {
            "type": ["object", "null"],
            "required": ["docs_say", "code_says", "note"],
            "properties": {
              "docs_say": { "enum": ["allowed", "denied", "conditional"] },
              "code_says": { "enum": ["allowed", "denied", "conditional"] },
              "note": { "type": "string" }
            }
          },
          "note": { "type": ["string", "null"] }
        }
      }
    },
    "assumptions": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["claim", "why_unconfirmed"],
        "properties": {
          "claim": { "type": "string" },
          "why_unconfirmed": { "type": "string" },
          "persona_id": { "type": ["string", "null"] },
          "journey_id": { "type": ["string", "null"] }
        }
      }
    },
    "sources_read": { "type": "array", "items": { "type": "string" } }
  }
}
```

**`journeys.schema.json` edits** (additive; `required` lists do not change; add no `description` keys, and no word containing `test`):

- In the candidate `properties`, add after `"actor"`: `"persona_id": { "type": "string" }`; and after `"depends_on"`: `"status": { "enum": ["kept", "trimmed"] }`, `"trim_reason": { "type": ["string", "null"] }`, `"user_supplied": { "type": "boolean" }`.
- At top level, between `"candidates"` and `"sources_read"`, add:

```json
    "clusters": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["id", "name", "description", "journey_ids", "rationale", "evidence"],
        "properties": {
          "id": { "type": "string" },
          "name": { "type": "string" },
          "description": { "type": "string" },
          "journey_ids": { "type": "array", "minItems": 1, "items": { "type": "string" } },
          "rationale": { "type": "string" },
          "evidence": { "type": "array", "items": { "type": "string" } }
        }
      }
    },
    "personas": { "type": "object" },
```

**`personas.example.json`** (write exactly this):

```json
{
  "contract_version": "1.0.0",
  "personas": [
    {
      "id": "P1",
      "name": "Customer",
      "kind": "human",
      "description": "A signed-in shopper who places and manages their own orders through the public HTTP API.",
      "use_cases": [
        { "summary": "Place an order", "evidence": ["README.md:22", "internal/http/routes.go:40"] },
        { "summary": "Cancel an order they placed", "evidence": ["docs/prd-cancellations.md:14"] }
      ],
      "evidence": ["internal/authz/roles.go:12", "README.md:22"],
      "roles": ["customer"],
      "authentication": "session cookie"
    },
    {
      "id": "P2",
      "name": "Support agent",
      "kind": "human",
      "description": "A staff member who acts on a customer's orders from the admin console.",
      "use_cases": [
        { "summary": "Cancel an order on a customer's behalf", "evidence": ["internal/http/admin_routes.go:18"] }
      ],
      "evidence": ["internal/authz/roles.go:13", "internal/http/admin_routes.go:9"],
      "roles": ["support"],
      "authentication": "single sign-on session"
    },
    {
      "id": "P3",
      "name": "Settlement job",
      "kind": "automation",
      "description": "A nightly scheduled job that settles shipped orders using a service account.",
      "use_cases": [
        { "summary": "Settle the orders shipped that day", "evidence": ["deploy/cronjob-settle.yaml:7"] }
      ],
      "evidence": ["deploy/cronjob-settle.yaml:7", "deploy/serviceaccount-settle.yaml:3"],
      "roles": ["svc-settlement"],
      "authentication": "service account token"
    },
    {
      "id": "P4",
      "name": "Partner integration",
      "kind": "automation",
      "description": "An external system that would create orders through the API with an API key.",
      "use_cases": [
        { "summary": "Create orders in bulk", "evidence": [] }
      ],
      "evidence": [],
      "roles": [],
      "authentication": null
    }
  ],
  "assumptions": [
    {
      "claim": "A partner integration creates orders with an API key.",
      "why_unconfirmed": "An API-key header is parsed at internal/http/middleware.go:31, but no document or key-issuing code names who holds a key.",
      "persona_ids": ["P4"]
    }
  ],
  "sources_read": ["D1", "README.md", "internal/authz/roles.go", "internal/http/admin_routes.go", "deploy/cronjob-settle.yaml"]
}
```

**`journeys.example.json`:** keep `contract_version`, `sources_read` and `surface_coverage` as they are. In J1 and J2 set `"actor": "Customer"` and add `"persona_id": "P1"`, `"status": "kept"`, `"trim_reason": null`; change nothing else in them (names, evidence and ranks are pinned by `tests/test_profile_html_report.py`). Append this third candidate and this `clusters` array:

```json
    {
      "id": "J3",
      "name": "Cancel an order from the admin console",
      "actor": "Support agent",
      "persona_id": "P2",
      "narrative": "A support agent cancels a customer's order and the order becomes cancelled.",
      "entry_point": "POST /admin/orders/{id}/cancel",
      "evidence": ["internal/http/admin_routes.go:18"],
      "business_criticality": "low",
      "rank": 3,
      "rationale": "An administrative variant of J2 that reaches the same handler.",
      "depends_on": ["J1"],
      "status": "trimmed",
      "trim_reason": "Near-duplicate of J2: same handler and outcome, reached from the admin console."
    }
```

```json
  "clusters": [
    {
      "id": "C1",
      "name": "Order lifecycle",
      "description": "Placing an order and ending it.",
      "journey_ids": ["J1", "J2", "J3"],
      "rationale": "All three act on the order resource under the /orders route prefix.",
      "evidence": ["internal/http/routes.go:40", "internal/http/admin_routes.go:18"]
    }
  ],
```

**`access-matrix.example.json`** (write exactly this; it has one cell for each of P1 to P4 against the kept journeys J1 and J2, shows all four `access` values, a docs-only cell and a conflict):

```json
{
  "contract_version": "1.0.0",
  "cells": [
    { "persona_id": "P1", "journey_id": "J1", "access": "allowed", "condition": null, "basis": "code",
      "evidence": ["internal/http/routes.go:40", "internal/authz/policy.go:21"], "doc_evidence": [],
      "doc_code_conflict": null },
    { "persona_id": "P1", "journey_id": "J2", "access": "conditional",
      "condition": "Only the customer who placed the order, and only before it ships.", "basis": "code_and_docs",
      "evidence": ["internal/authz/policy.go:34"], "doc_evidence": ["docs/prd-cancellations.md:14"],
      "doc_code_conflict": null },
    { "persona_id": "P2", "journey_id": "J1", "access": "denied", "condition": null, "basis": "code",
      "evidence": ["internal/authz/policy.go:21"], "doc_evidence": [],
      "doc_code_conflict": null },
    { "persona_id": "P2", "journey_id": "J2", "access": "allowed", "condition": null, "basis": "code_and_docs",
      "evidence": ["internal/authz/policy.go:36"], "doc_evidence": ["docs/prd-cancellations.md:19"],
      "doc_code_conflict": {
        "docs_say": "denied", "code_says": "allowed",
        "note": "The PRD says only the ordering customer may cancel; the policy also passes the support role."
      } },
    { "persona_id": "P3", "journey_id": "J1", "access": "denied", "condition": null, "basis": "docs",
      "evidence": [], "doc_evidence": ["docs/prd-cancellations.md:27"],
      "doc_code_conflict": null },
    { "persona_id": "P3", "journey_id": "J2", "access": "unknown", "condition": null, "basis": "none",
      "evidence": [], "doc_evidence": [],
      "doc_code_conflict": null, "note": "No check names the settlement service account on this route." },
    { "persona_id": "P4", "journey_id": "J1", "access": "unknown", "condition": null, "basis": "none",
      "evidence": [], "doc_evidence": [],
      "doc_code_conflict": null },
    { "persona_id": "P4", "journey_id": "J2", "access": "unknown", "condition": null, "basis": "none",
      "evidence": [], "doc_evidence": [],
      "doc_code_conflict": null }
  ],
  "assumptions": [
    {
      "claim": "An API-key caller can create orders.",
      "why_unconfirmed": "The API-key middleware at internal/http/middleware.go:31 sets no role, and no policy rule names it.",
      "persona_id": "P4", "journey_id": "J1"
    }
  ],
  "sources_read": ["internal/authz/policy.go", "internal/http/routes.go", "internal/http/middleware.go", "D1"]
}
```

- [ ] **Step 1: Write the failing tests** in `tests/test_personas_matrix_contracts.py` (pytest functions; `validate` from `tests/schema_check.py`; `CONTRACTS = REPO / "discover" / "references" / "contracts"`):
  - `test_new_schemas_are_profile_schemas`: `"personas"` and `"access-matrix"` are in `discover_origins.PROFILE_SCHEMAS`.
  - `test_examples_validate`: each of `personas`, `journeys`, `access-matrix` example validates against its schema (`validate(example, schema) == []`).
  - `test_enums_are_pinned`: persona `kind` is exactly `["human", "automation"]`; candidate `status` is `["kept", "trimmed"]`; cell `access` is `["allowed", "denied", "conditional", "unknown"]`; cell `basis` is `["code", "docs", "code_and_docs", "none"]`.
  - `test_unknown_enum_values_are_rejected` (parametrized): persona `kind: "robot"`, candidate `status: "paused"`, cell `access: "maybe"`, cell `basis: "guess"` each give one error.
  - `test_journeys_additions_are_optional`: a copy of the journeys example with `clusters` removed and every candidate stripped of `persona_id`, `status` and `trim_reason` still validates; `schema["required"] == ["contract_version", "candidates", "sources_read"]` and the candidate `required` list still contains `"actor"` and not `"persona_id"`.
  - `test_cluster_needs_a_member`: a cluster with `journey_ids: []` gives an error containing `at least 1 item`.
  - `test_examples_show_every_case`: the personas example has both kinds and one persona with empty `evidence`; the journeys example has one `trimmed` candidate with a non-empty `trim_reason`; the matrix example has all four `access` values, one non-null `doc_code_conflict` and one `basis: "docs"` cell.
  - `test_matrix_example_covers_personas_by_kept_journeys`: the set of `(persona_id, journey_id)` in the matrix example equals personas-example ids × kept journey ids of the journeys example, with no duplicate.
- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_personas_matrix_contracts.py -q`): the schema files do not exist.
- [ ] **Step 3: Write the two schemas and two examples, and edit the journeys schema and example,** exactly as above.
- [ ] **Step 4: `tests/discover_origins.py`:** `PROFILE_SCHEMAS = ("access-matrix", "docs", "journeys", "personas", "stack", "topology")`.
- [ ] **Step 5: The three expected pin changes** (the example now has a third candidate, J3, which depends on J1; the renderer is unchanged until Task 6, so it still draws J3). Verified against the unchanged renderer when this plan was written:
  - `tests/test_profile_html_inputs.py`, `test_cross_reference_diagnostics`: the `journeys` candidate count `== 3` becomes `== 4`.
  - `tests/test_profile_html_report.py`, `test_journey_edges_and_topology_groups`: the expected edge rows gain a fourth tuple `("J3", "J1")`, and the count of `data-dependency` paths `== 2` becomes `== 3`.
  - `tests/test_reportlib_page.py`: re-pin `PINNED_PROFILE_SHA256` (see "Re-pinning the report digest").
- [ ] **Step 6: Run** `uv run pytest tests/test_personas_matrix_contracts.py tests/test_profile_contracts.py tests/test_discover_origins.py tests/test_profile_html_inputs.py tests/test_profile_html_report.py tests/test_profile_html_cli.py tests/test_reportlib_page.py tests/test_resilience_contract.py -q`; expect PASS. If any other existing assertion fails, stop and report it; do not edit it. Then run the whole suite once (`uv run pytest -q`, in the background, about three minutes), because the examples are shared; expect PASS. Run the per-task gate.
- [ ] **Step 7: Commit** `feat(discover): personas and access-matrix contracts; journeys gains personas, clusters and trim status (#139, #140, #142)`.

---

### Task 2: Reference validator (`contractrefs.py`) and `validate.py` flags

**Files:**
- Create: `discover/scripts/contractrefs.py`
- Modify: `discover/scripts/validate.py`, `pyproject.toml` (add `"contractrefs"` to `[tool.ruff.lint.isort] known-first-party`)
- Test: `tests/test_contract_refs.py` (new)

**Interface** (`contractrefs.py`, stdlib only, no imports from other project modules):

```python
def is_trimmed(candidate: object) -> bool: ...  # True only for a dict whose status == "trimmed"
def kept_journey_ids(journeys: object) -> list[str]: ...  # ids of candidates that are not trimmed, in order
def persona_errors(personas: object, path: str = "$") -> list[str]: ...
def journey_errors(journeys: object, personas: object | None = None) -> list[str]: ...
def matrix_errors(matrix: object, personas: object | None, journeys: object) -> list[str]: ...
```

Every error is `"<json path>: <message>"`, with ids quoted by `repr` (for example `$.candidates[2].persona_id: unknown persona id 'P9'`). The functions never raise: a value of the wrong type (a non-dict document, a non-list `candidates`, a non-dict entry, a non-string id) yields one `"<path>: expected <type>"` error and that value is skipped. They implement the rules in the spec section "Validation → Rules", numbered the same way. Notes the spec leaves to this task:

- `journey_errors`: personas are in scope when the `personas` argument is not `None`, else when `journeys` has a `personas` key. When the embedded object is used, also return `persona_errors(embedded, "$.personas")`.
- Cluster membership counts every occurrence, so an id listed twice in one cluster is "in more than one cluster".
- `matrix_errors` computes the kept journeys with `kept_journey_ids`; a cell for a trimmed journey is an error that says `is trimmed`; missing pairs are reported once each at path `$.cells`.
- `matrix_errors(matrix, None, journeys)` is the report's mode for a matrix saved without `personas.json`: persona ids are not resolved (in cells or assumptions) and the every-pair coverage rule is skipped; every other rule still runs. `validate.py` never uses this mode: it requires `--personas`.

**`validate.py` command line** (spec section "`validate.py` command line"): parse with `jsonargs.JsonErrorParser` (same directory): positionals `contract` and `file`, options `--personas` and `--journeys`. Keep the existing messages: `unknown contract 'nope'; choose from: ...` and `cannot read <file>: ...`. Behavior by contract:

| Contract | `--personas` | `--journeys` | Checks after the schema |
|---|---|---|---|
| `personas` | usage error | usage error | `persona_errors` |
| `journeys` | optional; usage error if the document also embeds `personas` | usage error | embedded `personas` against `personas.schema.json` (path prefix `$.personas`); `journey_errors`; and, when no personas are in scope but some candidate has a `persona_id`, the error `$.candidates: persona_id present but no personas contract in scope; pass --personas` |
| `access-matrix` | required | required | each supplied file against its schema (errors prefixed `--personas: ` / `--journeys: `), then `matrix_errors` |
| any other | usage error | usage error | none (unchanged) |

Reference checks run only when the schema pass found no error. A supplied file that cannot be read or parsed is exit 2 (`cannot read <file>: ...`). Update the module docstring's usage text.

- [ ] **Step 1: Write the failing tests** in `tests/test_contract_refs.py` (pytest). Load the three examples from `discover/references/contracts/examples/` as the valid baseline and mutate deep copies. Assert on the path and the quoted id, not the whole message.
  - Baseline: `persona_errors(P) == []`, `journey_errors(J, P) == []`, `journey_errors(J) == []`, `matrix_errors(M, P, J) == []`.
  - Legacy: the pre-change shape (strip `persona_id`, `status`, `trim_reason` from every candidate and drop `clusters`) gives `journey_errors(doc) == []`.
  - Personas: duplicate id; empty `evidence` with no assumption (drop the assumption for P4) is an error naming `'P4'`; the same persona with `user_supplied: True` is not; `assumptions[0].persona_ids = ["P9"]` is an error.
  - Journeys: duplicate journey id; `status: "paused"`; `trimmed` with `trim_reason` null, empty and missing; `kept` with a `trim_reason` string; J2 `depends_on: ["J3"]` (kept depends on trimmed) is an error naming `'J3'`, while J3 depending on J1 is not; duplicate cluster id; cluster member `"J9"`; a candidate in no cluster; a candidate in two clusters; `clusters: []` with candidates present reports each candidate.
  - Journeys with personas in scope: `persona_id: "P9"` is an error at `$.candidates[0].persona_id`; a candidate missing `persona_id`; `clusters` missing gives an error at `$.clusters`; the same three cases with the personas contract embedded as `J["personas"]` instead of passed; an embedded personas object with a duplicate id reports a path starting `$.personas`.
  - Journeys without personas in scope: `persona_id: "P9"` gives no error from the function.
  - Matrix: unknown persona id; unknown journey id; a cell for trimmed `J3` says `is trimmed`; a duplicated cell; a removed cell is reported as missing, naming both ids; `conditional` with null condition; `allowed` with a condition; each `basis` mismatch (`code` with empty `evidence`, `docs` with empty `doc_evidence`, `code_and_docs` missing either, `none` with `access: "allowed"`, `unknown` with `basis: "code"`); conflict with equal readings; conflict whose `code_says` differs from `access`; conflict with `basis: "code"`; assumption with `persona_id: "P9"` and with `journey_id: "J9"`; assumption with both ids null is fine.
  - Matrix with `personas=None`: the example gives `[]`; a cell with `persona_id: "P9"` gives `[]`; a removed cell gives `[]`; a cell with `journey_id: "J9"`, a cell for trimmed `J3`, a duplicated cell and a `conditional` cell with no condition are each still errors.
  - Malformed shapes never raise (parametrized over the three functions): document `[]`, `None`, `"x"`; `candidates: {}`; a candidate `7`; `clusters: "x"`; `cells: [None]`; an id `7`. Each returns a non-empty list.
  - CLI (subprocess, as in `tests/test_depmodel_validate.py`): the three examples exit 0 (`personas`; `journeys --personas`; `access-matrix --personas --journeys`); `journeys` on the example without `--personas` exits 1 with `pass --personas` in the errors; a journeys file with `persona_id: "P9"` exits 1 and names `'P9'`; a matrix with an unknown journey id exits 1; `access-matrix` without `--journeys` exits 2 with one `{"error": ...}` object; `personas --personas x.json` exits 2; `synthesis --personas x.json` exits 2; `journeys --personas` on a document that embeds `personas` exits 2; an embedded personas object with `kind: "robot"` exits 1 with a path starting `$.personas`; a missing `--personas` file exits 2 with `cannot read`; an invalid `--journeys` file for `access-matrix` exits 1 with an error starting `--journeys: `. In every case stdout is empty.
- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_contract_refs.py -q`): `contractrefs` is not importable.
- [ ] **Step 3: Implement `contractrefs.py`.**
- [ ] **Step 4: Run the function tests; expect PASS; the CLI tests still fail.**
- [ ] **Step 5: Extend `validate.py`** and add `contractrefs` to `known-first-party` in `pyproject.toml`.
- [ ] **Step 6: Run** `uv run pytest tests/test_contract_refs.py tests/test_depmodel_validate.py tests/test_exposure_contract.py tests/test_exposure_coupling.py tests/test_depgraph_health.py tests/test_resilience_contract.py tests/test_schema_check_refs.py tests/test_profile_contracts.py -q` (the two added files shell out to `validate.py`, which now imports `contractrefs` and `jsonargs`); expect PASS. Run the per-task gate.
- [ ] **Step 7: Commit** `feat(discover): reference validation for personas, journeys and the access matrix (#139, #140, #142)`.

---

### Task 3: Exposure journey reader compatibility

**Files:**
- Modify: `discover/scripts/exposurelib/journeys.py`, `discover/skills/exposure/SKILL.md`
- Test: `tests/test_exposure_inputs.py` (extend)

**Behavior.** In `_journeys(doc, label)`, after the existing per-entry checks:

1. Call `contractrefs.journey_errors(doc)` (no `personas` argument: only an embedded `personas` object puts personas in scope). If it returns errors, raise `JourneyInputError(f"{label}: {errors[0]}")`, adding ` (and N more)` when there are more.
2. Leave out every candidate for which `contractrefs.is_trimmed` is true. The returned dicts keep their five keys.

An older document (no `status`, `clusters`, `persona_id` or `personas`) must load exactly as before. Add one sentence to step 3 of `discover/skills/exposure/SKILL.md`: journeys whose `status` is `trimmed` are not analyzed.

- [ ] **Step 1: Write the failing tests** in `tests/test_exposure_inputs.py`, using the existing helpers `_md_with`, `_journeys_md`, `_candidates_file` and `fixture_journeys`:
  - `test_trimmed_journeys_are_skipped_in_both_sources`: mark one fixture candidate `status: "trimmed"` with a `trim_reason`; it is absent from the result for a `docs/journeys.md` block and for a `--journeys` file; the others are present.
  - `test_unknown_status_is_rejected`: `status: "paused"` raises `JourneyInputError` matching `status`.
  - `test_trimmed_without_a_reason_is_rejected`.
  - `test_dangling_cluster_member_is_rejected`: add `clusters` covering every fixture id plus `"J99"`; raises, message names `'J99'`.
  - `test_embedded_personas_are_checked`: a block with `personas` (the personas example) where one candidate has `persona_id: "P9"` raises naming `'P9'`; with every candidate given `persona_id: "P1"` and one cluster covering all ids, it loads.
  - `test_candidate_file_with_persona_ids_and_no_personas_loads`: `persona_id` on every candidate, a valid `clusters`, no `personas` key: loads (ids are not checked there).
  - `test_legacy_document_is_unchanged`: `load_journeys` on `fixture_journeys_md()` returns the same list as before this task; assert it equals the six fixture journeys' five-key dicts sorted by id.
- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_exposure_inputs.py -q`) on the new tests only.
- [ ] **Step 3: Implement** the two changes and the SKILL.md sentence.
- [ ] **Step 4: Run** `uv run pytest tests/test_exposure_inputs.py tests/test_exposure_resolve.py tests/test_exposure_link.py tests/test_exposure_enrich.py tests/test_exposure_coupling.py tests/test_exposure_contract.py tests/test_exposure_report.py -q`; expect PASS. Run the per-task gate.
- [ ] **Step 5: Commit** `feat(discover): exposure skips trimmed journeys and checks journey references (#140)`.

---

### Task 4: `docs_fanout.py` (plan and merge)

**Files:**
- Create: `discover/scripts/docs_fanout.py`
- Modify: `scripts/verify-marketplace.sh` (add `"discover/scripts/docs_fanout.py"` to the `SCRIPTS` array, after `discover/scripts/exposure_report.py`)
- Test: `tests/test_docs_fanout.py` (new)

Stdlib only; start the file with the same `# /// script` header as `discover/scripts/profile_report.py`. Parse arguments with `jsonargs.JsonErrorParser`. Import `validate` from `validate` and `inside` from `pathguard` (both in `discover/scripts`). Write files with a temp file in the same directory and `os.replace`. All paths written into `plan.json` and the manifests are absolute. `DOC_TYPES`, the `authority` enum and the item shapes come from `discover/references/contracts/docs.schema.json`, read at run time; do not copy the enums into the script.

**`plan --ranked <ranked.json> --work-dir <dir> [--budget N] [--batch-size N]`** (defaults 150 and 10; each an integer >= 1, `--batch-size` <= 50).

- `ranked.json`, written by the skill: `{"sources_available": [...], "unavailable_sources": [...], "documents": [{"locator", "doc_type", "title", "last_modified", "why"?}, ...]}` with `documents` best first. Reject (exit 2, naming the offending entries): a missing key, a `doc_type` outside the schema enum, an empty or duplicate `locator`, a non-string `title`, a `last_modified` that is neither string nor null.
- The work dir must exist and must not contain `plan.json`, any `batch-*.json` or any `extract-*.json`; otherwise exit 2, naming the files found.
- Document at position `i` (from 1) gets `rank: i` and `corpus_id: "D<i>"`. The first `budget` documents are cut into batches `B01`, `B02`, … of `batch_size`. Every later document goes to the plan's `deferred` list as `{locator, doc_type, rank, why_deferred}` with `why_deferred` = `below the <budget>-document read budget`, plus `; <why>` when the entry has a `why`.
- Writes `plan.json`: `{"plan_id": <32 hex chars, uuid4>, "budget", "batch_size", "found", "sources_available", "unavailable_sources", "batches": [{"batch_id", "manifest", "extract", "documents": [{"corpus_id", "rank", "locator", "doc_type", "title", "last_modified"}]}], "deferred": [...]}` and one manifest `batch-<id>.json` per batch: `{"plan_id", "batch_id", "extract", "documents"}`. `extract` is `<work-dir>/extract-<id>.json`.
- Prints one JSON line: `{"plan", "plan_id", "found", "budgeted", "deferred", "batches": [{"batch_id", "manifest", "extract"}]}`.

**Extract file**, written by a batch reader: `{"plan_id", "batch_id", "status": "ok" | "failed", "failure_reason": string | null, "documents": [{"corpus_id", "read": "full" | "skimmed" | "failed", "authority"?, "doc_type"?, "failure_reason"?}], "requirements": [...], "journey_evidence": [...], "glossary": [...], "domain_invariants": [...], "open_questions": [...]}`. Requirements have the docs-contract shape without `id`.

**`merge --work-dir <dir> --out <file.json> --root <target>`.** `--root` is required; an `--out` inside it is refused (exit 2). No `plan.json` is exit 2. The merge rules, the batch-failure conditions and `coverage_confidence` are in the spec section "`discover:docs` (changed) → Merge rules". Details fixed here:

- Whole-batch failure reasons, used verbatim after `batch <id>: ` in `why_deferred`: `extract file missing`; `extract is not valid JSON`; `extract does not match this plan`; `reader reported failure: <failure_reason>`; `extract is invalid: <first validation error>`; `extract cites a document outside its batch: <corpus_id>`; `extract cites a document it did not read: <corpus_id>`.
- Validate each extract by building its schema from `docs.schema.json`: the `requirements` item schema with `"id"` removed from `required`, the `journey_evidence` and `glossary` item schemas as they are, string arrays for the last two lists, and `documents[]` as described above. An extract that lists a `corpus_id` not in its batch is invalid (the outside-its-batch reason).
- Per-document outcomes in a batch that did not fail: `read: "failed"` → deferred with `reader could not read the document: <failure_reason>`; a batch document absent from `documents[]` → deferred with `not reported by its batch reader`. A `corpus[]` entry for a read document needs `authority`; a missing one makes the extract invalid.
- An `extract-*.json` whose batch id is not in the plan is ignored.
- Modality and confidence orders for merging: `must > should > may` is not used (different modalities never merge); confidence `high > medium > low`.
- The merged document must validate against `docs.schema.json`; if it does not, exit 2 with `merged contract is invalid: <first error>` and write nothing.
- Exit 0 whenever a contract is written, including when batches failed. Prints one JSON line: `{"out", "found", "read", "deferred", "below_budget", "failed_batches": [ids], "failed_documents", "requirements", "journey_evidence", "glossary", "coverage_confidence"}`. `failed_documents` counts every document deferred for a reader or batch failure.
- Output is deterministic: running `merge` twice on one work dir writes identical bytes.

- [ ] **Step 1: Write the failing tests** in `tests/test_docs_fanout.py` (pytest; import the module's functions for unit cases and run the CLI with `subprocess.run([sys.executable, str(SCRIPT), ...], capture_output=True, text=True)`). Build inputs with small helpers: `ranked(n)` (n documents, `doc_type: "spec"`), `extract_for(plan, batch_index, **overrides)` (an `ok` extract that reports every batch document as `full`, `authority: "normative"`, with one requirement per document citing it).
  - Plan: 23 documents, `--budget 20 --batch-size 10` → two batches of 10 with ids `B01`, `B02`, corpus ids `D1`..`D20`, ranks 1..20, three deferred with ranks 21..23 and `below the 20-document read budget`; a `why` is appended after `; `; without flags the plan records `budget: 150` and `batch_size: 10`; manifests exist and repeat `plan_id` and `batch_id`; `plan_id` matches `^[0-9a-f]{32}$` and differs between two plans; all recorded paths are absolute.
  - Plan refusals, each exit 2 with one `{"error": ...}` line and nothing written: work dir missing; work dir already holding `plan.json`, a `batch-B01.json`, or an `extract-B01.json` (the message names the file); duplicate locator (named); `doc_type: "novel"`; `--budget 0`; `--batch-size 0`; `--batch-size 51`; `ranked.json` not JSON; `documents` not a list.
  - Merge, happy path over two batches: `corpus` has one entry per document with the plan's ids; the output validates against `docs.schema.json`; requirement ids are `R1`.. in rank order of first appearance; the summary has exactly the keys listed above with the right counts.
  - Dedupe: the same statement in both batches differing only in case, spacing and a trailing period, same modality → one requirement whose `source_refs` hold both refs in rank order, `actors` and `acceptance_criteria` unioned, `confidence` the higher of the two; same statement with `must` and `should` → two requirements; glossary `"Order"` and `"order"` with one definition → one entry with both `source_refs`; with two definitions → the higher-ranked definition, plus an `open_questions` line naming the term and both corpus ids; a repeated invariant appears once.
  - Batch failures (parametrized over the seven reasons above; batch `B02` fails, `B01` is fine): exit 0; every `B02` document is in `deferred[]` with `why_deferred` starting `batch B02: ` and containing the reason; none of them is in `corpus[]`; `B01` content is merged; `failed_batches == ["B02"]`; `coverage_confidence == "partial"`.
  - Per-document: `read: "failed"` → that document is deferred with the reader's reason, its neighbors are in `corpus[]`; an unreported document → `not reported by its batch reader`.
  - Leftovers: an `extract-B09.json` not in the plan is ignored; an extract written for an earlier plan (other `plan_id`) fails its batch with `does not match this plan`.
  - `coverage_confidence`: no documents at all → `low`; nothing deferred and no unavailable source → `high`; a non-empty `unavailable_sources` → `partial`.
  - `--out` inside `--root` → exit 2, no file; a merge that exits 2 leaves an existing `--out` file byte-identical; no `plan.json` → exit 2; missing `--root` → exit 2.
  - Two `merge` runs give identical bytes.
- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_docs_fanout.py -q`): the script does not exist.
- [ ] **Step 3: Implement `docs_fanout.py`** and add it to the `SCRIPTS` array.
- [ ] **Step 4: Run; expect PASS.** Run the per-task gate including `bash scripts/verify-marketplace.sh`.
- [ ] **Step 5: Commit** `feat(discover): docs_fanout.py plans reader batches and merges their extracts (#141)`.

---

### Task 5: `discover:docs` fan-out procedure

**Files:**
- Create: `discover/references/docs-batch-reader.md`
- Modify: `discover/skills/docs/SKILL.md`, `discover/references/doc-sources.md`, `discover/references/contracts/examples/docs.example.json`, `tests/test_profile_html_report.py`, `tests/test_reportlib_page.py`
- Test: `tests/test_docs_fanout_skill.py` (new)

**`docs/SKILL.md`.** Follow the spec section "`discover:docs` (changed)". Keep steps 1 to 4 and every existing rule. Changes:

- Usage: `/discover:docs [path] [--budget N]`, with a sentence that the default is 150 and that the budget applies only when subagents can be dispatched.
- "Output location": handed a run dir, save the contract to `<run_dir>/docs.json` and reply with the path and the summary, not the JSON; with no run dir, create one with `mktemp -d` outside the target repo; never write into the target repo.
- Replace steps 5 to 12 with the fan-out steps of the spec (work dir, `plan`, dispatch, `merge`, reply). The work-dir step is two commands, because `mktemp -d` does not create parents: `mkdir -p "<run_dir>/work/docs"`, then `mktemp -d "<run_dir>/work/docs/fanout-XXXXXX"`. Give the two commands in full, in the house form `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/docs_fanout.py plan ...` and `... merge ...`, with the `python3` fallback sentence `discover/skills/stack/SKILL.md` uses. Describe `ranked.json` (the three keys, documents best first, optional `why`).
- The dispatch step: one `general-purpose` subagent per batch, at most five running at once, each given the absolute path of `references/docs-batch-reader.md` and its manifest path; the main session does not read extract files and records only each reader's one-line status.
- A paragraph headed `**No-subagent fallback:**` that begins with the house sentence "If your harness cannot dispatch subagents (no Task tool)", says this includes running as a subagent, keeps the old inline procedure (the previous steps 5 to 12, including extraction, staleness, glossary, invariants, open questions and confidence) with a 25-document budget, uses the `why_deferred` wording from the spec, and requires the summary to say that the 150-document budget needs subagent dispatch.
- The summary still states documents read out of documents found, and names failed batches.

**`docs-batch-reader.md`.** The instructions a reader follows: read the manifest; for each document, read it with the capability that reaches it; extract requirements (no `id`), journey evidence, glossary, invariants and open questions with `source_refs` using the manifest's `corpus_id` and a heading anchor; record `staleness`, `authority`, a corrected `doc_type`, and `read: full | skimmed | failed` with a `failure_reason`; write the extract to the manifest's `extract` path and nowhere else; reply with exactly one line (`<batch_id> ok <read>/<total>` or `<batch_id> failed: <reason>`). State the extract's top-level fields, including the echoed `plan_id` and `batch_id`. Rules: never return document text; never read source code; never build a retrieval mechanism; a document that cannot be reached is `read: failed`, not a stop.

**`doc-sources.md`** "Budget" section: 150 by default, overridable, 25 inline when subagents cannot be dispatched; the rest of the paragraph stays.

**`docs.example.json`:** the `deferred[0].why_deferred` text becomes `below the 150-document read budget; generated reference with no normative language`, and `tests/test_profile_html_report.py` line 386 pins the new wording (`below the 150-document read budget`). The docs example feeds the pinned report digest, so re-pin `PINNED_PROFILE_SHA256` in `tests/test_reportlib_page.py` (see "Re-pinning the report digest").

- [ ] **Step 1: Write the failing tests** in `tests/test_docs_fanout_skill.py` (read the files as text):
  - SKILL.md contains `--budget`, `150`, `docs_fanout.py plan`, `docs_fanout.py merge`, `--root`, `${CLAUDE_PLUGIN_ROOT}/references/docs-batch-reader.md`, `general-purpose`, `**No-subagent fallback:**`, `no Task tool`, `25-document`, `mkdir -p`, and `<run_dir>/docs.json`; it still contains `Never build a retrieval mechanism` and `Never read source code`; it does not contain `test-integration`.
  - The fallback paragraph comes after the dispatch step (index comparison).
  - `docs-batch-reader.md` contains `plan_id`, `batch_id`, `extract`, `never return document text` (case-insensitive) and `source code`.
  - `doc-sources.md` contains `150` and no longer contains `Deep-read at most 25 documents`.
  - The docs example still validates against `docs.schema.json` and its deferred reason contains `150-document`.
- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_docs_fanout_skill.py -q`).
- [ ] **Step 3: Write the reference file and edit the skill, the reference, the example and the pinned string.**
- [ ] **Step 4: Check every claim against source:** each flag, default, file name and summary key written in the prose is read back from `discover/scripts/docs_fanout.py`, not from this plan.
- [ ] **Step 5: Run** `uv run pytest tests/test_docs_fanout_skill.py tests/test_profile_html_report.py tests/test_reportlib_page.py tests/test_profile_contracts.py tests/test_plugin_structure.py tests/test_itest_coupling.py tests/test_dependency_model_coupling.py -q`; expect PASS. Run the per-task gate (all four commands).
- [ ] **Step 6: Commit** `feat(discover): docs deep-reads 150 documents by fanning out to batch readers (#141)`.

---

### Task 6: Report rendering

**Files:**
- Modify: `discover/scripts/reportlib/inputs.py`, `discover/scripts/reportlib/render.py`, `discover/scripts/reportlib/assets.py` (styles only), `discover/scripts/profile_report.py`, `discover/skills/project-report/SKILL.md`
- Test: `tests/test_profile_html_inputs.py`, `tests/test_profile_html_report.py`, `tests/test_profile_html_cli.py` (extend), `tests/test_reportlib_page.py` (re-pin)

Implement the spec section "Report rendering". Details fixed here:

- `inputs.py`: `_OPTIONAL_CONTRACT_NAMES = ("personas", "access-matrix")`. `ProfileBundle` gains `absent: list[str] = field(default_factory=list)` as its last field (existing positional constructions keep working). For each optional name: if `<artifact_dir>/<name>.json` does not exist, append the file name to `absent` (check with `Path.exists()`, never by opening it); otherwise load, schema-validate and version-check it exactly like a required contract and store it in `contracts[name]`. `_reference_diagnostics` adds, each prefixed with the file name: `contractrefs.journey_errors(journeys, personas)` (personas passed only when loaded); `contractrefs.persona_errors` when personas are loaded; `contractrefs.matrix_errors(matrix, personas, journeys)` when the matrix is loaded, with `personas` the loaded contract or `None`; and, when it is `None`, the single extra diagnostic `access-matrix.json: persona ids not checked; personas.json not supplied`.
- `render.py`: `_SECTIONS` becomes Overview, Stack and build, Documentation and requirements, Personas (key `personas`), Candidate journeys, Access matrix (key `access-matrix`), Deployment, Gaps and assumptions, Evidence and supplied artifacts. Journey rows keep `data-record="journeys/candidates/<index>"` with the original index and gain `data-status="kept"` or `"trimmed"`; each cluster group is wrapped in an element with `data-cluster="<id>"`; matrix cells are `<td>` elements with `data-access` and `data-persona`/`data-journey` attributes and a class `access-<value>`. Every user-controlled string goes through the existing escaping helpers. `source_refs` treats `evidence` in `personas/personas`, `journeys/clusters` and `access-matrix/cells` (and `doc_evidence` in cells) as original source references.
- The text of an `unknown` cell is `unknown` (or `unknown (no cell recorded)`), never contains the word `allowed`, and its class is `access-unknown`.
- The dependency graph and the edge table cover kept journeys only. A trimmed journey's `depends_on` is shown in its record details in the trimmed table.
- `profile_report.py`: add an optional file to `inputs` only when it exists; update the `artifact_dir` help text.
- `project-report/SKILL.md`: the four required files stay required; `personas.json` and `access-matrix.json` are optional; when one is absent the report says so and is still written; an invalid one is an error like any other contract.

- [ ] **Step 1: Write the failing tests.**
  - `tests/test_profile_html_inputs.py`: with only the four files, `bundle.absent == ["personas.json", "access-matrix.json"]`, the contract set is unchanged and `diagnostics == []`; with both example files copied in, both are in `bundle.contracts`, `absent == []` and `diagnostics == []`; an invalid optional file fails with `ReportInputError` naming the file (parametrized: persona `kind: "robot"`, `contract_version: "9.0.0"`, malformed JSON, a matrix cell `access: "maybe"`); diagnostics name the id and file for: a candidate `persona_id: "P9"` with personas loaded, a cluster member `"J9"`, a matrix cell with `persona_id: "P9"`, a matrix cell with `journey_id: "J9"`, a removed matrix cell; a matrix without personas yields the `persona ids not checked` diagnostic; `test_explicit_support_only` still passes (the loader opens no file it was not given).
  - `tests/test_profile_html_report.py`: update the expected `h2` list to the nine sections. In `test_journey_edges_and_topology_groups`, undo Task 1's two pin changes: the expected edge rows are again the three tuples without `("J3", "J1")` and the `data-dependency` path count is again `== 2`, because trimmed J3 is no longer drawn. Add a fixture `full_bundle` (the `bundle` fixture plus `personas` and `access-matrix` from the examples). New tests: absent files → the Personas and Access matrix sections each contain `not supplied` and Gaps lists both file names; personas → both kinds' tables, the four names, a use case summary, and the P4 assumption in Gaps; clusters → a `data-cluster="C1"` group titled `Order lifecycle` containing J1 and J2 rows and not J3, and a trimmed table containing J3, its `trim_reason` and `data-status="trimmed"`; persona column shows `Customer` with personas loaded and `P1` without; no `clusters` key → no `data-cluster` element, J1 and J2 in the flat table, J3 still only in the trimmed table; a kept journey in no cluster appears under `Unclustered`; matrix → for each example cell the `<td>` with matching `data-persona`/`data-journey` has the right `data-access`, the conditional cell shows its condition, the P2/J2 cell says `docs and code disagree`, the P3/J1 cell says `documented only`; every `data-access="unknown"` cell has class `access-unknown` and no `allowed` in its text; a removed cell renders `unknown (no cell recorded)`; no column for trimmed J3; matrix without personas → rows labeled by persona id; a hostile string (`<script>alert(1)</script>`) as a persona name and as a condition appears escaped and creates no `script` element; rendering twice gives identical output.
  - `tests/test_profile_html_cli.py`: with the two optional example files copied into the artifact dir the saved HTML contains `Order lifecycle` and `docs and code disagree`; without them it contains `not supplied` and the exit code is 0.
- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_profile_html_inputs.py tests/test_profile_html_report.py tests/test_profile_html_cli.py -q`) on the new and updated tests.
- [ ] **Step 3: Implement `inputs.py`,** then run the inputs tests; expect PASS.
- [ ] **Step 4: Implement `render.py`, the styles, `profile_report.py` and the SKILL.md text.**
- [ ] **Step 5: Re-pin** `PINNED_PROFILE_SHA256` in `tests/test_reportlib_page.py` (see "Re-pinning the report digest"); the renderer changed, so the digest must. Then **run** the three files plus `tests/test_reportlib_page.py tests/test_reportlib_output.py tests/test_exposure_report.py tests/test_resilience_report.py tests/test_plugin_structure.py -q`; expect PASS. Then run the whole suite once (`uv run pytest -q`, in the background), because `reportlib` is shared by three report CLIs; expect PASS. Run the per-task gate (all four commands).
- [ ] **Step 6: Commit** `feat(discover): project-report renders personas, journey clusters and the access matrix (#139, #140, #142)`.

---

### Task 7: `discover:personas` skill and `discover:journeys` changes

**Files:**
- Create: `discover/skills/personas/SKILL.md`, `discover/references/persona-sources.md`
- Modify: `discover/skills/journeys/SKILL.md`, `discover/references/journey-sources.md`, `tests/discover_origins.py`, `scripts/verify-marketplace.sh`, `README.md`
- Test: `tests/test_personas_journeys_skills.py` (new)

**`personas/SKILL.md`.** Layout as `discover/skills/journeys/SKILL.md` (Reference, Contract and Example lines with `${CLAUDE_PLUGIN_ROOT}` paths; Usage; Input; Output location; Procedure; Rules). Frontmatter:

```yaml
---
name: personas
description: Identify the kinds of users a system has, human (end user, admin, operator, auditor) and automation (CI pipelines, service accounts, integrations, scheduled jobs, API clients, agents), each with its use cases and file:line evidence. Read-only. Use when profiling an unfamiliar project, before journey discovery or an access-control review. Emits the discover:personas contract.
---
```

Procedure and rules: the spec section "`discover:personas` (new)", one numbered step per spec step. Usage `/discover:personas [path]`. Standalone invocation runs `discover:stack`, then `discover:docs`. Output location: handed a run dir, save `<run_dir>/personas.json` and reply with the path and the summary; otherwise emit the contract as the reply (or the session scratchpad if large); never write into the target repo. The validation step gives the command in full: `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py personas <file.json>` (exit 0 = valid; `python3` when `uv` is unavailable). The skill says its output is for a human to confirm and that the caller runs the confirmation gate; it names no consumer plugin.

**`persona-sources.md`.** Sections: source priority (docs-contract actors first; then role and permission definitions; authorization middleware and guards; route groups and UI areas; CLI commands); the automation pass, one bullet per kind with where to look (CI workflow files; Kubernetes ServiceAccounts, IAM roles and workload identities; webhook and integration handlers and OAuth client registrations; cron entries, CronJobs and scheduler registrations; API-key and client-credential handling; agent and bot definitions); merging rules (two names for one role are one persona; one role used by a human and by a job is two personas); what is not a persona (a library, an internal function, the system itself, a downstream dependency the system calls); the evidence rule (direct evidence, or an `assumptions[]` entry); and the closing rule: *a persona is someone or something outside the system that starts an interaction with it.*

**`journeys/SKILL.md`.** Follow the spec section "`discover:journeys` (changed)":

- Input adds the `discover:personas` contract; standalone invocation becomes stack, docs, then personas.
- Output location as for personas, with `<run_dir>/journeys.json`.
- Procedure: draft (with `persona_id` and `actor`), evidence, rank, `depends_on`, cluster, review pass, `surface_coverage`, validate, summary. The validate command in full: `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py journeys <file.json> --personas <personas.json>`; when the personas contract was handed over as JSON, save it to a scratch file outside the target repo first.
- Remove "Emit at most 12 candidates". State that every qualifying journey is emitted and that trimming marks, never deletes.
- Keep the three existing rules and "This phase proposes. It does not decide. The caller runs the confirmation gate." Do not write `test-integration` anywhere.

**`journey-sources.md`.** Add persona `use_cases[]` to the source list as item 2 (renumber the rest); add a "Clustering" section (group by shared resource, route prefix or docs-contract vocabulary; one cluster per journey; a cluster of one is fine; record the rationale and evidence); add a "Review pass" section (near-duplicate: same handler or same outcome for the same persona, or an administrative variant of a kept journey; off the critical path: reachable only through an optional feature and `low` criticality; never trim a `critical` journey as off the critical path; never trim a journey a kept journey depends on; the reason names the duplicated journey id); state that `rank` is dense over kept and trimmed candidates. Replace the "An internal cron task with no actor" bullet with: a scheduled job with no observable outcome anyone waits on; a job that is an automation persona's use case and has an observable outcome is a journey.

**Derived artifacts (same commit):** `tests/discover_origins.py` `PROFILE_SKILLS = ("docs", "journeys", "personas", "project-report", "stack", "topology")`; `scripts/verify-marketplace.sh` discover entry gains `personas` between `package` and `platform`; `README.md` under `### discover` gains a `- **personas** — …` bullet after **journeys** (kinds, use cases, evidence, the contract), and the **journeys** bullet says journeys reference personas, are grouped into clusters, are no longer capped, and near-duplicates are marked trimmed.

- [ ] **Step 1: Write the failing tests** in `tests/test_personas_journeys_skills.py` (text checks):
  - `personas/SKILL.md`: frontmatter `name: personas`; contains `human`, `automation`, each of `CI`, `service account`, `integration`, `scheduled job`, `API client`, `agent` (case-insensitive); `assumptions[]`; `validate.py personas`; `<run_dir>/personas.json`; `discover:stack` and `discover:docs`; `Read-only` or `read-only`; a rule about never recording a credential value; not `test-integration`.
  - `persona-sources.md` contains `CronJob`, `ServiceAccount`, `webhook` and the closing rule's phrase `starts an interaction`.
  - `journeys/SKILL.md`: contains `discover:personas`, `persona_id`, `clusters`, `trimmed`, `trim_reason`, `validate.py journeys`, `--personas`, `<run_dir>/journeys.json`, `The caller runs the confirmation gate`; does not contain `at most 12` or `test-integration`; the cluster step comes before the review step, and both before the validate step (index comparisons).
  - `journey-sources.md` contains `## Clustering` and `## Review pass`, and no longer contains `An internal cron task with no actor`.
  - `"personas" in discover_origins.PROFILE_SKILLS`.
- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_personas_journeys_skills.py -q`).
- [ ] **Step 3: Write the skill and reference, edit the journeys skill and reference, and update the three derived artifacts.**
- [ ] **Step 4: Check every claim against source:** flags, file names and field names in the prose are read back from `validate.py` and the schemas.
- [ ] **Step 5: Run** `uv run pytest tests/test_personas_journeys_skills.py tests/test_discover_origins.py tests/test_itest_coupling.py tests/test_dependency_model_coupling.py tests/test_plugin_structure.py tests/test_codex_manifests.py tests/test_shortcut_skills.py -q`; expect PASS. Run the per-task gate (all four commands).
- [ ] **Step 6: Commit** `feat(discover): personas skill; journeys reference personas, cluster, and trim instead of capping (#139, #140)`.

---

### Task 8: `discover:access-matrix` skill

**Files:**
- Create: `discover/skills/access-matrix/SKILL.md`, `discover/references/access-sources.md`
- Modify: `tests/discover_origins.py`, `scripts/verify-marketplace.sh`, `README.md`
- Test: `tests/test_access_matrix_skill.py` (new)

**`access-matrix/SKILL.md`.** Same layout as Task 7's skills. Frontmatter:

```yaml
---
name: access-matrix
description: Build an access-control matrix of personas against journeys, where each cell is allowed, denied, conditional or unknown with file:line evidence from role checks, authorization middleware, policy files and documented requirements, and cells where documentation and code disagree are flagged. Read-only. Use when reviewing who can do what in a system. Emits the discover:access-matrix contract.
---
```

Procedure and rules: the spec section "`discover:access-matrix` (new)". Usage `/discover:access-matrix [path]`. Input: the `personas` and `journeys` contracts plus `stack` and `docs`; standalone invocation runs `discover:stack`, `discover:docs`, `discover:personas`, `discover:journeys` in that order. Output location: `<run_dir>/access-matrix.json` when handed a run dir, as in Task 7. State these rules in the skill's own words: one cell for every persona and every kept journey, none for trimmed journeys; the absence of a check is never `allowed`; an inference makes the cell `unknown` and adds an assumption; `unknown` is a result, not a failure; on a documentation and code disagreement record both readings in `doc_code_conflict`, set `access` to what the code enforces, and do not adjudicate; nothing is executed and no endpoint is called; never record a credential value. The validate command in full: `uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py access-matrix <file.json> --personas <personas.json> --journeys <journeys.json>`. The skill must not contain `test-integration` or `discover:` followed by a dependency skill name (write "the security discovery skill" if you must refer to it; better, do not).

**`access-sources.md`.** Where authorization is decided (router-level middleware and its scope; per-handler guards, decorators and annotations; policy engines and their rule files; role and permission tables; gateway and ingress configuration; database row-level security; Kubernetes RBAC and cloud IAM for automation personas); how to map a check to a persona (`roles[]`, then the persona's evidence); how to decide a cell, as a table of the four values with what evidence each needs and its `basis`; the documented-only case (`basis: docs`); what counts as a conflict; and the closing rule: *no evidence, no verdict: the cell is `unknown`.*

**Derived artifacts (same commit):** `PROFILE_SKILLS = ("access-matrix", "docs", "journeys", "personas", "project-report", "stack", "topology")`; the discover entry in `scripts/verify-marketplace.sh` becomes `"discover:development:access-matrix,config,dependency-model,dependency-report,docs,exposure,journeys,network,package,personas,platform,project-profile,project-report,resilience,security,service,stack,synthesize,topology"`; `README.md` gains `- **access-matrix** — …` as the first bullet under `### discover` (what a cell is, the four values, the conflict flag, read-only, the contract).

- [ ] **Step 1: Write the failing tests** in `tests/test_access_matrix_skill.py`:
  - SKILL.md: frontmatter `name: access-matrix`; contains `allowed`, `denied`, `conditional`, `unknown`, `doc_code_conflict`, `validate.py access-matrix`, `--personas`, `--journeys`, `<run_dir>/access-matrix.json`, `discover:personas`, `discover:journeys`, `kept`; contains a sentence matching `(?i)absence of a check is n(ever|ot)`; contains `do not adjudicate` (case-insensitive); not `test-integration`.
  - `discover_origins.dependency_skill_refs(text) == []` for the SKILL.md text.
  - `access-sources.md` contains `middleware`, `row-level security`, `basis` and `no evidence, no verdict` (case-insensitive).
  - `"access-matrix" in discover_origins.PROFILE_SKILLS`.
- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_access_matrix_skill.py -q`).
- [ ] **Step 3: Write the skill and reference and update the three derived artifacts.**
- [ ] **Step 4: Check every claim against source** (`validate.py`, the schema, `contractrefs.py`).
- [ ] **Step 5: Run** `uv run pytest tests/test_access_matrix_skill.py tests/test_discover_origins.py tests/test_itest_coupling.py tests/test_dependency_model_coupling.py tests/test_plugin_structure.py tests/test_codex_manifests.py -q`; expect PASS. Run the per-task gate (all four commands).
- [ ] **Step 6: Commit** `feat(discover): access-matrix skill (#142)`.

---

### Task 9: Wiring: project-profile, integration-test-plan, arazzo

**Files:**
- Modify: `discover/skills/project-profile/SKILL.md`, `test-integration/skills/integration-test-plan/SKILL.md`, `test-api-workflows/skills/arazzo/SKILL.md`, `test-api-workflows/references/arazzo-authoring.md`
- Test: `tests/test_shortcut_skills.py`, `tests/test_itest_coupling.py`, `tests/test_openapi_coupling.py` (extend)

**`project-profile/SKILL.md`.** Steps: 0 setup (unchanged); 1 `discover:stack`; 2 `discover:docs` with the stack contract and the artifact directory as its run dir (it saves `docs.json`; this skill runs in the main session so docs can dispatch its readers); 3 `discover:personas` (saves `personas.json`); 4 `discover:journeys` with the stack, docs and personas contracts (saves `journeys.json`; the final message says the journeys are unconfirmed candidates); 5 `discover:access-matrix` with the personas and journeys contracts (saves `access-matrix.json`); 6 `discover:topology` with `[path]` and the stack contract (keep the existing sentence about not re-running stack); 7 `discover:project-report`. The backticked skill tokens must first appear in exactly that order: do not name a later skill in an earlier step. Update the frontmatter `description` and the intro to the six skills and six saved contracts. Do not touch `disable-model-invocation` or `argument-hint`.

**`integration-test-plan/SKILL.md`.** Follow the spec section "Wiring". Do not mention `docs/journeys.md` before Phase 5.

- Phase 0: the preflight list adds `discover:personas`. Reword the last paragraph: the question is asked here because the phases after it run unattended (the documentation phase's batch readers and the Phase 3 subagents cannot ask anything).
- Phase 1: after the stack gate, create a run dir with `mktemp -d` outside the repository and hand it to every discovery phase.
- Phase 2: `discover:docs` is invoked in the main session, with the run dir; say why (it dispatches its own batch readers, which a subagent cannot do); it returns a path and a summary.
- Phase 3: each subagent is handed the `stack` contract and the path of the saved `docs` contract. The journeys row becomes: invokes `discover:personas`, then `discover:journeys` handed the personas contract; returns the personas and journeys contracts. Keep the no-subagent fallback paragraph.
- Phase 4: map requirements, read from the saved `docs` contract, onto kept journey candidates.
- Phase 5: five lists, in the spec's order. Keep the sentence beginning "**Subagents cannot ask the user anything". Add the self-check before writing. Rewrite the persisted-doc bullet list to the five parts in the spec, and state: the block is the only fenced `json` block in the file; it holds the confirmed journeys (all `status: "kept"`), `clusters`, and the confirmed personas contract under `personas`; journeys left trimmed are listed in the "Trimmed journeys" prose section and are not in the block; a persona or journey added at the gate carries `"evidence": []` and `"user_supplied": true`.
- Phase 6 step 2: "each approved journey" means each kept, confirmed journey.

**`arazzo/SKILL.md` and `arazzo-authoring.md`.** One workflow per kept confirmed journey; a candidate whose `status` is `trimmed` is skipped; when the block has `clusters`, the gate table is grouped by cluster; an older journeys doc without `personas`, `clusters` or `status` is read exactly as before. In the authoring reference, add `"persona_id": "P1", "status": "kept"` to the worked-example journey and one sentence on skipping trimmed journeys.

- [ ] **Step 1: Update and write the failing tests.**
  - `tests/test_shortcut_skills.py`: the pinned chain becomes `["stack", "docs", "personas", "journeys", "access-matrix", "topology", "project-report"]`.
  - `tests/test_itest_coupling.py`: `test_design_preflights_all_four_profile_skills` also checks `discover:personas` (rename it `..._all_five_...`); add `test_design_runs_docs_in_the_main_session` (the Phase 2 text between `## Phase 2` and `## Phase 3` contains `main session`); `test_design_runs_personas_before_journeys` (in the Phase 3 text, `discover:personas` comes before `discover:journeys`); `test_gate_confirms_personas_and_clustered_journeys` (the Phase 5 text contains `persona`, `cluster`, `trimmed`, `restore`); `test_confirmed_block_is_single_and_holds_personas` (the text contains `only fenced` and `"personas"` or `` `personas` `` after `phase 5`).
  - `tests/test_openapi_coupling.py`: `test_arazzo_skips_trimmed_journeys_and_reads_older_docs` (the arazzo skill contains `trimmed`, `cluster` and `as before`); the authoring reference contains `trimmed`.
- [ ] **Step 2: Run; expect FAIL** (`uv run pytest tests/test_shortcut_skills.py tests/test_itest_coupling.py tests/test_openapi_coupling.py -q`).
- [ ] **Step 3: Edit the four files.**
- [ ] **Step 4: Run** the three test files plus `tests/test_plugin_structure.py tests/test_codex_manifests.py tests/test_dependency_model_coupling.py -q`; expect PASS. Run the per-task gate (all four commands).
- [ ] **Step 5: Commit** `feat: wire personas, clusters and the access matrix into project-profile, the journey gate and arazzo (#139, #140, #142)`.

---

### Task 10: Derived artifacts, documentation and final verification

**Files:**
- Modify: `docs/ARCHITECTURE.md`, `README.md`, `discover/.claude-plugin/plugin.json` (description only), `.claude-plugin/marketplace.json` (discover description only), `discover/requirements.json`, and the files `uv run scripts/gen_codex_manifests.py` regenerates (`discover/.codex-plugin/plugin.json`, `.agents/plugins/marketplace.json`)

- [ ] **Step 1: Descriptions (text only, no `version` change).** In `discover/.claude-plugin/plugin.json` and the discover entry of `.claude-plugin/marketplace.json` (the two strings stay identical), add to the project side: who its users are, human and automation (personas), and which persona may perform which journey (access-matrix); and change "the workflows its users actually perform (journeys)" to say they are grouped into clusters. Run `uv run scripts/gen_codex_manifests.py`. Expected diff: the two generated files, descriptions only.
- [ ] **Step 2: `discover/requirements.json`.** Extend the `uv` entry's `why` to name the new users: `docs` runs `docs_fanout.py`, and `personas`, `journeys` and `access-matrix` run `validate.py`, the same way with the same `python3` fallback. No other change.
- [ ] **Step 3: `README.md`.** In `### discover`: the **docs** bullet states the 150-document default, `--budget`, the subagent fan-out and the 25-document inline fallback; the **project-profile** bullet names the six skills and six saved contracts; the **project-report** bullet names the optional personas and access-matrix files; the "project skills" sentence lists `personas` and `access-matrix`. In `### test-integration`: the **integration-test-plan** bullet says the gate confirms personas and clustered journeys. In `### test-api-workflows`: nothing unless a statement there is now wrong. The plugin count in the opening paragraph does not change.
- [ ] **Step 4: `docs/ARCHITECTURE.md`.**
  - Graph: add `p_personas["personas"]` and `p_matrix["access-matrix"]` to the `discover` subgraph, and the edges `p_stack -- "stack" --> p_personas`, `p_docs -- "docs" --> p_personas`, `p_personas -- "personas" --> p_journeys`, `p_stack -- "stack" --> p_matrix`, `p_docs -- "docs" --> p_matrix`, `p_personas -- "personas" --> p_matrix`, `p_journeys -- "journeys" --> p_matrix`, `p_personas -. "saved personas.json, optional" .-> p_report`, `p_matrix -. "saved access-matrix.json, optional" .-> p_report`, `i_design -- "orchestrates" --> p_personas`.
  - "Reading the core chain": `project-report` consumes four required and two optional saved contracts; `docs` fans deep reading out to batch readers and hands large contracts over as files in the run dir; `integration-test-plan` confirms personas with the journeys, and `docs/journeys.md` holds the confirmed personas and clustered journeys in its one JSON block.
  - Catalog: new `personas` and `access-matrix` rows (value, outputs, consumes); update the `docs` row (150-document default, fan-out), the `journeys` row (consumes `personas`; clusters; trimmed candidates), `project-report` (optional saved `personas`, `access-matrix`), `project-profile` (six skills, six contracts), `exposure` (trimmed journeys are not analyzed), `integration-test-plan` (five project skills; the doc holds personas and clusters) and `arazzo` (kept journeys).
  - Entry points: the "Understand an unfamiliar repo" row lists the six skills; add a row "See who may do what" → `/discover:access-matrix` → runs `/discover:stack`, `docs`, `personas` and `journeys` when handed no contracts.
  - Re-render the graph; do not eyeball it. Extract the Mermaid block to a scratch file outside the repository and run:

    ```bash
    export NVM_DIR=~/.nvm; . "$NVM_DIR/nvm.sh"
    npx -y -p @mermaid-js/mermaid-cli mmdc -i <scratch>/graph.mmd -o <scratch>/out.svg
    ```

    Expected: exit 0 and an SVG. Do not commit the scratch files.
- [ ] **Step 5: Check every doc claim against source:** each flag, default, path, file name and count written in README and ARCHITECTURE is read back from the scripts, schemas and SKILL.md files, not from this plan. Check the public text for private hostnames, account names and absolute checkout paths (there should be none).
- [ ] **Step 6: No version moved.** `git diff main -- '*/.claude-plugin/plugin.json' .claude-plugin/marketplace.json '*/.codex-plugin/plugin.json' | rg '^[+-].*"version"'` prints nothing; `rg -n '"contract_version"' discover/references/contracts/examples/personas.example.json discover/references/contracts/examples/access-matrix.example.json discover/references/contracts/examples/journeys.example.json` shows `1.0.0` three times.
- [ ] **Step 7: Run the five CI checks** from the repository root (the full pytest run in the background) and keep each tail for the report:

  ```bash
  uv run ruff check .
  uv run ruff format --check .
  uv run pytest -q
  uv run scripts/gen_codex_manifests.py --check
  bash scripts/verify-marketplace.sh
  ```

  Expected: all five pass.
- [ ] **Step 8: Acceptance trace.** In the task report, list each acceptance criterion of #139, #140, #141 and #142 with the file and test that satisfies it. A criterion with no test is reported as open, not as done.
- [ ] **Step 9: Commit** `docs: architecture, README and manifests for personas, journey clusters, docs fan-out and the access matrix (#139-#142)`. Report completion and stop: no merge, no push, no pull request.

## Self-review notes (for the controller)

- Spec coverage: Human decision 1 → Tasks 1, 2, 7; decision 2 → Tasks 1, 2, 3, 7, 9; decision 3 → Tasks 4, 5; decision 4 → Tasks 1, 2, 8; decision 5 → Tasks 6, 9; decision 6 → Tasks 3, 9; decision 7 → Global Constraints and Task 10 Step 6.
- State (spec section "State") is tested in Task 4: the dirty-work-dir refusal, the stale-`plan_id` extract, the untouched `--out` on failure, and the identical second merge.
- The gate's check of the confirmed block is prose (Task 9). Its deterministic counterpart is the exposure reader (Task 3). This split is Architect choice 8 in the spec.

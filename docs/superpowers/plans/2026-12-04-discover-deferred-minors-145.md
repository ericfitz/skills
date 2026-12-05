# Discover Deferred Minor Findings Implementation Plan (#145)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the six minor findings deferred from the #139 to #142 reviews: two skill-prose handoffs that rewrite or do not name a saved contract, one misleading validator message, and three test improvements.

**Architecture:** No new module, contract or tool. `contractrefs.py` gains one helper that says `missing` for an absent required key; three `test-integration` discovery skills gain the run-dir save clause the `discover` skills already have; two orchestrating skills read saved files instead of rewriting replies; three test files assert on content.

**Tech Stack:** Python >= 3.11 stdlib, `uv run`, pytest, ruff. No new dependency.

**Verified before writing:** every item was checked against the code at commit `d1af835` (table below). Every diff in this plan was applied from this document to a scratch export of the repository at that commit: the new tests fail before the change where a failure is claimed and pass after, and with all four tasks applied (together with the #143 plan) all five done-gate commands passed (`3584 passed, 1 skipped`; 16 Codex manifests in sync; `verify-marketplace.sh` `FAIL: 0`). `git apply --check` accepted every diff against the working tree at `d1af835`.

## Global Constraints

- **No version moves.** Do not change `version` in any `plugin.json`, in `.claude-plugin/marketplace.json`, or any `contract_version`. No schema file changes in this plan.
- **No derived-artifact steps apply.** No plugin or skill is added, removed or renamed. Do not touch `scripts/verify-marketplace.sh`, the Codex manifests, `README.md` or `docs/ARCHITECTURE.md` (its line 16 already states the run-dir convention Task 4 brings three skills in line with).
- **`report/scripts/runreport/contractrefs.py` must stay byte-identical to `discover/scripts/contractrefs.py`.** `tests/test_run_report_inputs.py::test_contractrefs_copy_is_identical` enforces it. Edit the `discover` file, then copy it over the `report` file with `cp` and check with `cmp`. Never edit the copy by hand.
- **Cite by heading, not by line number.** `test-integration/skills/integration-test-plan/SKILL.md` was being re-wrapped by other work when this plan was written. The diffs here are against `d1af835`; if a file's wrapping or nearby text has changed, make the same change by content under the named heading. The prose tests collapse whitespace, so wrapping does not affect them. If you cannot find the text a diff changes, stop and report.
- **Exact literals.** The message for an absent required key is `<path>: missing` (the wording `contractrefs.py` already uses for `persona_id` and `clusters`). A present value of the wrong type keeps `<path>: expected array` or `<path>: expected string`. The saved file names are `topology.json`, `personas.json`, `journeys.json`, `conventions.json`, `critique.json`, `state.json`.
- This is a non-package uv project: run everything with `uv run`; never call `python`, `pytest` or `ruff` directly. Search with `rg` and always give a path.
- Tests live in the flat `tests/` directory.
- Discovery skills stay read-only against the target repository: a contract is saved in the run dir, never in the repo.
- American English. Stage only the files a task names; never `git add -A`. `HANDOFF.md` stays untracked. No pull request, no merge, no push. End each commit message with the attribution lines your dispatch gives you.
- A task that cannot be completed as written stops and reports. It does not weaken a test, widen a rule or edit a file the task does not name.

### Done gate (run all five after each task; show the result)

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run scripts/gen_codex_manifests.py --check
bash scripts/verify-marketplace.sh
```

## Findings verified against the code at `d1af835`

| # | Issue item | Evidence | Status |
|---|---|---|---|
| 1 | `discover/skills/exposure/SKILL.md`: hand `discover:journeys` the run dir and read the saved `journeys.json` instead of rewriting its reply | `discover/skills/exposure/SKILL.md:63-68` (step 3) still says "write its contract with the file-writing tool as exact JSON to `<run_dir>/journeys.json`". `discover/skills/journeys/SKILL.md:37-39` already saves `<run_dir>/journeys.json` when handed a run dir. `tests/test_exposure_coupling.py:166-168` pins the old wording (`count(...) >= 2`) | Live. Task 3 |
| 2 | `integration-test-plan/SKILL.md`: name the saved file for topology, conventions, critique and state, and say how Phase 6 reads them | "Phase 3" names only `personas.json` and `journeys.json`; its table column is "Returns". "Phase 6" has no read instruction. Wider than reported: `test-integration/skills/conventions/SKILL.md:52`, `critique/SKILL.md:54` and `state/SKILL.md:51` only "Emit the contract" and have no run-dir clause, so those three skills cannot save a file today (`discover:topology` can: `discover/skills/topology/SKILL.md:30-34`) | Live. Task 4 |
| 3 | `tests/test_personas_matrix_contracts.py`: enum-rejection tests pin the error count | `tests/test_personas_matrix_contracts.py:85-89`: `assert len(validate(bad, schema)) == 1` | Live. Task 2 |
| 4 | `discover/scripts/contractrefs.py`: a missing required list reads "expected array" | `_list_field` at `discover/scripts/contractrefs.py:43-49` (callers: `personas` :65, `candidates` :115, `cells` :216) and `clusters[].journey_ids` at :190-193. The issue's line numbers are from the file's first commit and only "47" still lands on the message. Same pattern for required strings: `_string_id` :52-58 (callers :91, :131, :185) and the cell `persona_id`/`journey_id` checks :231-238 | Live. Task 1 |
| 5 | Test the persona-with-assumption branch of the journeys gate fixture | `tests/test_journeys_gate_doc.py:36-66`: `gate_block()` builds one persona with `"user_supplied": True` and `"assumptions": []`. Also found: that persona's `"use_cases": ["Place an order"]` (line 43) violates `personas.schema.json` (items are objects with `summary` and `evidence`); nothing validated the fixture against the schema | Live. Task 2 (fixture fixed and schema-checked too) |
| 6 | `tests/test_docs_fanout_skill.py`: read the `status` enum from `extract_schema(...)` | `tests/test_docs_fanout_skill.py:112`: `"status": ["ok", "failed"]`. The enum is defined at `discover/scripts/docs_fanout.py:253` | Live. Task 2 |

No item is already fixed or wrong: there is no "no change" row.

## Issue #145 item mapping

| Issue item | Task |
|---|---|
| 1. exposure: hand `discover:journeys` the run dir, read the saved `journeys.json` | Task 3 |
| 2. integration-test-plan: name each saved file; say how Phase 6 reads them | Task 4 |
| 3. enum-rejection tests assert on content | Task 2 |
| 4. `contractrefs.py`: "missing" instead of "expected array" | Task 1 |
| 5. persona-with-assumption branch of the gate fixture | Task 2 |
| 6. `status` enum read from `extract_schema(...)` | Task 2 |

The four tasks touch disjoint files and can run in any order. In one working tree run them one at a time: each task's done gate is the whole suite, so a task run alongside another would see that task's failing-first tests. Parallel execution needs separate worktrees.

## Decisions this plan makes (flag to the reviewer)

- **Item 2, how the files get saved.** `conventions`, `critique` and `state` gain an "Output location" section with the wording `discover:personas` and `discover:journeys` use. The alternative, having each subagent rewrite its skill's reply into a file, is the pattern item 1 removes, so it was not chosen. No contract or schema changes.
- **Item 4, scope.** The issue names lists. A missing required string id read "expected string" in the same way, so those five sites are fixed in the same task (Definition of Done B: fix every instance of the pattern). Optional keys that default (`assumptions`, `assumptions[].persona_ids`, matrix `assumptions[].persona_id` and `journey_id`) are not required keys and are unchanged.
- **Item 3, what "content" means.** Each enum test now asserts that there is at least one error and that every error starts with the mutated field's path, the rejected value and `not in enum`. The count is no longer pinned.

## Same pattern elsewhere (listed, not fixed here)

- **Rewriting a skill's reply into a file (item 1's pattern).** `discover/skills/exposure/SKILL.md` step 2 and `test-integration/skills/chaos-plan/SKILL.md` step 2 ("Work dir and inputs") both write `discover:synthesize`'s emitted contract to a file "with the file-writing tool as exact JSON". They cannot read a saved file yet: `discover/skills/synthesize/SKILL.md` emits the synthesis contract as its reply (step 6) and never saves `synthesis.json`. Fixing them needs an output-location clause in `discover:synthesize` first. Follow-up issue for the main session to file.
- **"expected array" for an absent key (item 4's pattern).** `report/scripts/runreport/apis.py:143-158` raises `$.workflows: expected array` and `workflowId: expected string` when the key is absent. It is a different module (Arazzo input for the run report) with its own tests (`tests/test_run_report_apis.py:127`). Add it to the same follow-up issue or a second one.

---

### Task 1: `contractrefs.py` says "missing" for an absent required key

**Files:**
- Modify: `discover/scripts/contractrefs.py`
- Modify (by copying, never by hand): `report/scripts/runreport/contractrefs.py`
- Test: `tests/test_contract_refs.py`

**Closes:** item 4.

**Behavior.** One helper, `_absent_or(doc, key, expected)`, returns `"missing"` when `key not in doc` and `f"expected {expected}"` otherwise. It replaces the literal at seven sites:

| Path reported | Absent key | Present, wrong type |
|---|---|---|
| `$.personas` (and `$.personas.personas` when embedded) | `missing` | `expected array` |
| `$.candidates` | `missing` | `expected array` |
| `$.cells` | `missing` | `expected array` |
| `$.clusters[i].journey_ids` | `missing` | `expected array` |
| `<entry>.id` for personas, candidates and clusters | `missing` | `expected string` |
| `$.cells[i].persona_id` | `missing` | `expected string` |
| `$.cells[i].journey_id` | `missing` | `expected string` |

A key that is present with the value `null` is a wrong type, not missing. Nothing else in the file changes: no rule is added or removed, and the functions still never raise.

- [ ] **Step 1: Write the tests**

Apply this diff to `tests/test_contract_refs.py` (four tests inserted before the `# CLI` section):

````diff
--- a/tests/test_contract_refs.py
+++ b/tests/test_contract_refs.py
@@ -336,6 +336,70 @@
     assert matrix_errors(M, P, load("journeys"))
 
 
+# Missing versus wrong type (#145)
+
+
+def at(errors, path):
+    """Every error recorded at exactly this path."""
+    return [e for e in errors if e.startswith(f"{path}: ")]
+
+
+def test_missing_required_list_reads_missing(P, J, M):
+    del P["personas"]
+    assert at(persona_errors(P), "$.personas") == ["$.personas: missing"]
+    kept = load("journeys")
+    del J["clusters"][0]["journey_ids"]
+    assert at(journey_errors(J), "$.clusters[0].journey_ids") == ["$.clusters[0].journey_ids: missing"]
+    del J["candidates"]
+    assert at(journey_errors(J), "$.candidates") == ["$.candidates: missing"]
+    del M["cells"]
+    assert at(matrix_errors(M, load("personas"), kept), "$.cells") == ["$.cells: missing"]
+
+
+def test_wrong_type_list_still_reads_expected_array(P, J, M):
+    P["personas"] = None
+    assert at(persona_errors(P), "$.personas") == ["$.personas: expected array"]
+    kept = load("journeys")
+    J["clusters"][0]["journey_ids"] = "J1"
+    assert at(journey_errors(J), "$.clusters[0].journey_ids") == ["$.clusters[0].journey_ids: expected array"]
+    J["candidates"] = {}
+    assert at(journey_errors(J), "$.candidates") == ["$.candidates: expected array"]
+    M["cells"] = "x"
+    assert at(matrix_errors(M, load("personas"), kept), "$.cells") == ["$.cells: expected array"]
+
+
+def test_missing_required_id_reads_missing(P, J, M):
+    del P["personas"][0]["id"]
+    assert at(persona_errors(P), "$.personas[0].id") == ["$.personas[0].id: missing"]
+    kept = load("journeys")
+    del J["candidates"][0]["id"]
+    del J["clusters"][0]["id"]
+    errs = journey_errors(J)
+    assert at(errs, "$.candidates[0].id") == ["$.candidates[0].id: missing"]
+    assert at(errs, "$.clusters[0].id") == ["$.clusters[0].id: missing"]
+    del M["cells"][0]["persona_id"]
+    del M["cells"][1]["journey_id"]
+    errs = matrix_errors(M, load("personas"), kept)
+    assert at(errs, "$.cells[0].persona_id") == ["$.cells[0].persona_id: missing"]
+    assert at(errs, "$.cells[1].journey_id") == ["$.cells[1].journey_id: missing"]
+
+
+def test_wrong_type_id_still_reads_expected_string(P, J, M):
+    P["personas"][0]["id"] = None
+    assert at(persona_errors(P), "$.personas[0].id") == ["$.personas[0].id: expected string"]
+    kept = load("journeys")
+    J["candidates"][0]["id"] = 7
+    J["clusters"][0]["id"] = ["C1"]
+    errs = journey_errors(J)
+    assert at(errs, "$.candidates[0].id") == ["$.candidates[0].id: expected string"]
+    assert at(errs, "$.clusters[0].id") == ["$.clusters[0].id: expected string"]
+    M["cells"][0]["persona_id"] = 7
+    M["cells"][1]["journey_id"] = None
+    errs = matrix_errors(M, load("personas"), kept)
+    assert at(errs, "$.cells[0].persona_id") == ["$.cells[0].persona_id: expected string"]
+    assert at(errs, "$.cells[1].journey_id") == ["$.cells[1].journey_id: expected string"]
+
+
 # CLI
 
 
````

- [ ] **Step 2: Run the tests and confirm the regression tests fail**

Run: `uv run pytest tests/test_contract_refs.py -q`
Expected: `2 failed, 82 passed`. The failures are `test_missing_required_list_reads_missing` (`'$.personas: expected array' != '$.personas: missing'`) and `test_missing_required_id_reads_missing` (`'$.personas[0].id: expected string' != '$.personas[0].id: missing'`). The two `test_wrong_type_..._still_reads_...` tests pass already: they guard the behavior that must not change.

- [ ] **Step 3: Change `discover/scripts/contractrefs.py`**

````diff
--- a/discover/scripts/contractrefs.py
+++ b/discover/scripts/contractrefs.py
@@ -3,7 +3,8 @@
 
 Pure functions over parsed JSON. Each returns a list of "<json path>: <message>"
 strings (empty means consistent), quotes ids with repr, and never raises: a
-value of the wrong type is one "<path>: expected <type>" error and is skipped.
+value of the wrong type is one "<path>: expected <type>" error and is skipped,
+and an absent required key is one "<path>: missing" error.
 Schema validation stays in validate.py; these run after it passes.
 
 Stdlib only, no imports from other project modules.
@@ -40,11 +41,16 @@
     return set()
 
 
+def _absent_or(doc, key, expected):
+    """The message for a required key with no usable value: "missing" when the key is absent."""
+    return "missing" if key not in doc else f"expected {expected}"
+
+
 def _list_field(doc, key, path, errors):
-    """The list at doc[key], or None after recording an "expected array" error."""
+    """The list at doc[key], or None after recording a "missing" or "expected array" error."""
     value = doc.get(key)
     if not isinstance(value, list):
-        errors.append(f"{path}.{key}: expected array")
+        errors.append(f"{path}.{key}: {_absent_or(doc, key, 'array')}")
         return None
     return value
 
@@ -53,7 +59,7 @@
     """entry["id"] when it is a string; otherwise record the error and return None."""
     value = entry.get("id")
     if not isinstance(value, str):
-        errors.append(f"{path}.id: expected string")
+        errors.append(f"{path}.id: {_absent_or(entry, 'id', 'string')}")
         return None
     return value
 
@@ -189,7 +195,7 @@
             seen.add(cid)
         members = cluster.get("journey_ids")
         if not isinstance(members, list):
-            errors.append(f"{here}.journey_ids: expected array")
+            errors.append(f"{here}.journey_ids: {_absent_or(cluster, 'journey_ids', 'array')}")
             continue
         for j, member in enumerate(members):
             if not isinstance(member, str):
@@ -229,12 +235,12 @@
         jid = cell.get("journey_id")
         pair_ok = True
         if not isinstance(pid, str):
-            errors.append(f"{here}.persona_id: expected string")
+            errors.append(f"{here}.persona_id: {_absent_or(cell, 'persona_id', 'string')}")
             pair_ok = False
         elif resolve_personas and pid not in known_personas:
             errors.append(f"{here}.persona_id: unknown persona id {pid!r}")
         if not isinstance(jid, str):
-            errors.append(f"{here}.journey_id: expected string")
+            errors.append(f"{here}.journey_id: {_absent_or(cell, 'journey_id', 'string')}")
             pair_ok = False
         elif jid not in all_journeys:
             errors.append(f"{here}.journey_id: unknown journey id {jid!r}")
````

- [ ] **Step 4: Copy it over the report plugin's copy and check**

```bash
cp discover/scripts/contractrefs.py report/scripts/runreport/contractrefs.py
cmp discover/scripts/contractrefs.py report/scripts/runreport/contractrefs.py && echo identical
```

Expected: `identical`.

- [ ] **Step 5: Run the tests and confirm they pass**

Run: `uv run pytest tests/test_contract_refs.py tests/test_run_report_inputs.py tests/test_run_report_fixtures.py tests/test_journeys_gate_doc.py tests/test_exposure_inputs.py -q`
Expected: all pass (`tests/test_contract_refs.py` alone: `84 passed`).

- [ ] **Step 6: Confirm no other reader depends on the old wording**

Run: `rg -n "expected array|expected string" tests discover report test-integration --glob '!*.json'`
Expected: in `tests/`, only `tests/test_contract_refs.py` (wrong-type assertions) and `tests/test_run_report_apis.py:127` (a different module). Any other test or fixture that expects the old text for an absent key is a finding: stop and report it.

- [ ] **Step 7: Run the done gate**

Run the five commands under "Done gate". Expected: all pass. Show the output.

- [ ] **Step 8: Commit**

```bash
git add discover/scripts/contractrefs.py report/scripts/runreport/contractrefs.py tests/test_contract_refs.py
git commit -m "fix(discover): contractrefs reports an absent required key as missing, not as a wrong type (#145)"
```

---

### Task 2: Test improvements (enum content, assumption-backed persona, `status` enum from the script)

**Files:**
- Modify: `tests/test_personas_matrix_contracts.py`
- Modify: `tests/test_journeys_gate_doc.py`
- Modify: `tests/test_docs_fanout_skill.py`

**Closes:** items 3, 5 and 6.

These are test-only changes. No production code changes, so no test here fails first against production code; each step says how to confirm the new assertion is sensitive.

**Behavior.**

- Item 3: every `_mut_*` helper returns the start of the error the validator must produce (`<path>: <repr(value)> not in enum `); the test asserts there is at least one error and that every error starts with it.
- Item 5: `gate_block()`'s persona becomes schema-valid (`use_cases` items are objects) and the existing acceptance test checks it against `personas.schema.json`. A new `assumption_block()` has the persona backed by an assumption instead of `user_supplied`. Three new tests: accepted when the assumption names the persona; rejected with the exact `contractrefs` message when it has no evidence, no flag and no assumption; rejected when an assumption names a persona that is not in the block.
- Item 6: the expected `status` enum comes from `docs_fanout.extract_schema(SCHEMA)["properties"]["status"]["enum"]`.

- [ ] **Step 1: Change `tests/test_personas_matrix_contracts.py`**

````diff
--- a/tests/test_personas_matrix_contracts.py
+++ b/tests/test_personas_matrix_contracts.py
@@ -47,28 +47,44 @@
     assert cell["basis"]["enum"] == ["code", "docs", "code_and_docs", "none"]
 
 
+# Each mutator sets one enum field to a value outside its enum and returns the
+# start of the error the validator must report: the field's path and the value.
+
+
 def _mut_persona_kind(ex):
     ex["personas"][0]["kind"] = "robot"
+    return "$.personas[0].kind: 'robot' not in enum "
 
 
 def _mut_candidate_status(ex):
     ex["candidates"][0]["status"] = "paused"
+    return "$.candidates[0].status: 'paused' not in enum "
 
 
 def _mut_cell_access(ex):
     ex["cells"][0]["access"] = "maybe"
+    return "$.cells[0].access: 'maybe' not in enum "
 
 
 def _mut_cell_basis(ex):
     ex["cells"][0]["basis"] = "guess"
+    return "$.cells[0].basis: 'guess' not in enum "
 
 
+def _conflict_index(ex):
+    return next(i for i, c in enumerate(ex["cells"]) if c["doc_code_conflict"])
+
+
 def _mut_conflict_docs_say(ex):
-    next(c for c in ex["cells"] if c["doc_code_conflict"])["doc_code_conflict"]["docs_say"] = "sometimes"
+    i = _conflict_index(ex)
+    ex["cells"][i]["doc_code_conflict"]["docs_say"] = "sometimes"
+    return f"$.cells[{i}].doc_code_conflict.docs_say: 'sometimes' not in enum "
 
 
 def _mut_conflict_code_says(ex):
-    next(c for c in ex["cells"] if c["doc_code_conflict"])["doc_code_conflict"]["code_says"] = "sometimes"
+    i = _conflict_index(ex)
+    ex["cells"][i]["doc_code_conflict"]["code_says"] = "sometimes"
+    return f"$.cells[{i}].doc_code_conflict.code_says: 'sometimes' not in enum "
 
 
 @pytest.mark.parametrize(
@@ -85,8 +101,9 @@
 def test_unknown_enum_values_are_rejected(name, mutate):
     schema, example = _load(name)
     bad = copy.deepcopy(example)
-    mutate(bad)
-    assert len(validate(bad, schema)) == 1
+    expected = mutate(bad)
+    errors = validate(bad, schema)
+    assert errors and all(e.startswith(expected) for e in errors), errors
 
 
 def test_journeys_additions_are_optional():
````

- [ ] **Step 2: Run it, then prove it is sensitive**

Run: `uv run pytest tests/test_personas_matrix_contracts.py -q`
Expected: `15 passed`.

Sensitivity check: in `_mut_cell_access`, temporarily change the returned string to start with `$.cells[1].access`, run the same command, and confirm `test_unknown_enum_values_are_rejected[access-matrix-_mut_cell_access]` fails. Restore the line and confirm `15 passed` again. Report both results.

- [ ] **Step 3: Change `tests/test_journeys_gate_doc.py`**

In short: one import and one constant near the top, the `use_cases` line in `gate_block()`, one assert in `test_gate_written_doc_is_accepted`, then `assumption_block()` and three tests appended at the end of the file. The diff shows the append interleaved with the closing lines of the last existing test, which is unchanged.

````diff
--- a/tests/test_journeys_gate_doc.py
+++ b/tests/test_journeys_gate_doc.py
@@ -12,8 +12,10 @@
 
 import contractrefs
 from exposurelib.journeys import JourneyInputError, load_journeys
+from schema_check import validate
 
 EXAMPLE = Path(__file__).resolve().parents[1] / "discover" / "references" / "contracts" / "examples"
+PERSONAS_SCHEMA = EXAMPLE.parent / "personas.schema.json"
 
 
 def _journey(jid, persona, depends=()):
@@ -40,7 +42,7 @@
         "name": "Customer",
         "kind": "human",
         "description": "Buys things.",
-        "use_cases": ["Place an order"],
+        "use_cases": [{"summary": "Place an order", "evidence": []}],
         "evidence": [],
         "user_supplied": True,
     }
@@ -74,6 +76,7 @@
 
 def test_gate_written_doc_is_accepted(tmp_path):
     block = gate_block()
+    assert validate(block["personas"], json.loads(PERSONAS_SCHEMA.read_text(encoding="utf-8"))) == []
     assert contractrefs.journey_errors(block) == []
     _write(tmp_path, block)
     kind, journeys = load_journeys(tmp_path, None)
@@ -93,6 +96,53 @@
 def test_restored_journey_keeping_trim_reason_is_rejected(tmp_path):
     block = copy.deepcopy(gate_block())
     block["candidates"][1]["trim_reason"] = "was trimmed"
+    _write(tmp_path, block)
+    with pytest.raises(JourneyInputError):
+        load_journeys(tmp_path, None)
+
+
+def assumption_block():
+    """gate_block() with P1 backed by an assumption instead of user_supplied: no evidence, no flag."""
+    block = gate_block()
+    del block["personas"]["personas"][0]["user_supplied"]
+    block["personas"]["assumptions"] = [
+        {
+            "claim": "A customer places orders.",
+            "why_unconfirmed": "No document or code names who places an order.",
+            "persona_ids": ["P1"],
+        }
+    ]
+    return block
+
+
+def test_persona_named_only_by_an_assumption_is_accepted(tmp_path):
+    block = assumption_block()
+    schema = json.loads(PERSONAS_SCHEMA.read_text(encoding="utf-8"))
+    assert validate(block["personas"], schema) == []
+    assert contractrefs.journey_errors(block) == []
+    _write(tmp_path, block)
+    kind, journeys = load_journeys(tmp_path, None)
+    assert kind == "confirmed"
+    assert [j["id"] for j in journeys] == ["J1", "J2"]
+
+
+def test_persona_with_no_evidence_no_flag_and_no_assumption_is_rejected(tmp_path):
+    block = assumption_block()
+    block["personas"]["assumptions"] = []
+    errors = contractrefs.journey_errors(block)
+    assert [e for e in errors if e.startswith("$.personas.personas[0].evidence: ")] == [
+        "$.personas.personas[0].evidence: persona 'P1' has no evidence, is not user_supplied and is in no assumption"
+    ]
+    _write(tmp_path, block)
+    with pytest.raises(JourneyInputError):
+        load_journeys(tmp_path, None)
+
+
+def test_assumption_naming_a_removed_persona_is_rejected(tmp_path):
+    block = assumption_block()
+    block["personas"]["assumptions"][0]["persona_ids"] = ["P1", "P9"]
+    errors = contractrefs.journey_errors(block)
+    assert errors == ["$.personas.assumptions[0].persona_ids[1]: unknown persona id 'P9'"]
     _write(tmp_path, block)
     with pytest.raises(JourneyInputError):
         load_journeys(tmp_path, None)
````

- [ ] **Step 4: Run it, then prove the fixture fix matters**

Run: `uv run pytest tests/test_journeys_gate_doc.py -q`
Expected: `6 passed`.

Sensitivity check: temporarily restore `"use_cases": ["Place an order"],` in `gate_block()`, run the same command, and confirm `test_gate_written_doc_is_accepted` and `test_persona_named_only_by_an_assumption_is_accepted` fail with `$.personas[0].use_cases[0]: expected type object, got str`. Restore the fixed line and confirm `6 passed`. Report both results.

- [ ] **Step 5: Change `tests/test_docs_fanout_skill.py`**

````diff
--- a/tests/test_docs_fanout_skill.py
+++ b/tests/test_docs_fanout_skill.py
@@ -109,7 +109,7 @@
         "modality": req["modality"]["enum"],
         "confidence": req["confidence"]["enum"],
         "read": list(docs_fanout.READ_VALUES),
-        "status": ["ok", "failed"],
+        "status": docs_fanout.extract_schema(SCHEMA)["properties"]["status"]["enum"],
     }
     inlined = _inlined_enums()
     for key, values in expected.items():
````

- [ ] **Step 6: Run it**

Run: `uv run pytest tests/test_docs_fanout_skill.py -q`
Expected: `11 passed`.

- [ ] **Step 7: Run the done gate**

Run the five commands under "Done gate". Expected: all pass. Show the output.

- [ ] **Step 8: Commit**

```bash
git add tests/test_personas_matrix_contracts.py tests/test_journeys_gate_doc.py tests/test_docs_fanout_skill.py
git commit -m "test(discover): enum tests assert content, gate fixture covers an assumption-backed persona, status enum read from the script (#145)"
```

---

### Task 3: `discover:exposure` hands `discover:journeys` the run dir

**Files:**
- Modify: `discover/skills/exposure/SKILL.md` (the read-only paragraph before "Usage", and step 3 of "Procedure")
- Test: `tests/test_exposure_coupling.py`

**Closes:** item 1.

**Behavior.** Step 3 of "Procedure" no longer writes the journeys contract from the reply. When there is no `docs/journeys.md`, the skill invokes `discover:journeys` by name, handing it the run dir; that skill saves `<run_dir>/journeys.json` and replies with the path and a summary; the saved file is passed to step 4 unchanged. The read-only paragraph near the top lists the contracts saved in the run dir by invoked discovery skills, so its "only files written" statement stays true (`discover:journeys` run standalone also saves what it invokes, for example `personas.json`). Step 2 (the synthesis contract) is unchanged: see "Same pattern elsewhere".

- [ ] **Step 1: Write the failing test**

Apply this diff to `tests/test_exposure_coupling.py`. It replaces `test_skill_writes_saved_contracts_with_the_file_writing_tool_as_exact_json` (which required the old wording twice) with a test scoped to step 2, and adds the step 3 test:

````diff
--- a/tests/test_exposure_coupling.py
+++ b/tests/test_exposure_coupling.py
@@ -163,9 +163,24 @@
     assert "redo steps 8 through 11" in prose()
 
 
-def test_skill_writes_saved_contracts_with_the_file_writing_tool_as_exact_json():
+def test_skill_writes_the_synthesis_contract_with_the_file_writing_tool_as_exact_json():
+    step2 = prose().split("2. Obtain the `synthesis` contract", 1)[1].split("3. Journeys:", 1)[0]
+    assert step2.count("with the file-writing tool as exact JSON") == 1
+
+
+def test_skill_hands_journeys_the_run_dir_and_reads_the_saved_file():
     text = prose()
-    assert text.count("with the file-writing tool as exact JSON") >= 2
+    step3 = text.split("3. Journeys:", 1)[1].split("4. Resolve:", 1)[0]
+    for phrase in (
+        "invoke `discover:journeys` by name, handing it the run dir",
+        "saves its contract as `<run_dir>/journeys.json`",
+        "never rewrite the contract from the reply",
+        "reported as candidates, not confirmed journeys",
+    ):
+        assert phrase in step3, phrase
+    assert "file-writing tool" not in step3
+    intro = text.split("## Usage", 1)[0]
+    assert "`synthesis.json`, `journeys.json` and whatever `discover:journeys` saves beside it" in intro
 
 
 def test_skill_vocabulary_matches_the_validators():
````

- [ ] **Step 2: Run the tests and confirm the new one fails**

Run: `uv run pytest tests/test_exposure_coupling.py -q`
Expected: `1 failed, 28 passed`. The failure is `test_skill_hands_journeys_the_run_dir_and_reads_the_saved_file` (`invoke `discover:journeys` by name, handing it the run dir` not in step 3).

- [ ] **Step 3: Change `discover/skills/exposure/SKILL.md`**

````diff
--- a/discover/skills/exposure/SKILL.md
+++ b/discover/skills/exposure/SKILL.md
@@ -19,7 +19,9 @@
 run dir and nothing is written into the target; the only files written are the
 run-dir files listed below (`graphify-out/graph.json`, `graph.calls.json`,
 `exposure.resolution.json`, `exposure.json`, `exposure.review.json`,
-`synthesis.exposure.json`), the HTML report, and the `cache/last_query_stamp`
+`synthesis.exposure.json`), the contracts saved in the run dir by the discovery
+skills this skill invokes (`synthesis.json`, `journeys.json` and whatever
+`discover:journeys` saves beside it), the HTML report, and the `cache/last_query_stamp`
 files that `graphify path` and `graphify explain` write beside whichever graph
 file they are given (`<run_dir>/graphify-out/cache/` and a temporary directory).
 Overlapping runs in one run dir are not supported: the run dir is keyed by
@@ -62,9 +64,10 @@
 
 3. Journeys: when `<scan_root>/docs/journeys.md` exists the script reads its
    last `json` block (the confirmed set) and ignores any journeys file.
-   Otherwise invoke `discover:journeys` by name and write its contract with the
-   file-writing tool as exact JSON to
-   `<run_dir>/journeys.json`; the links are then reported as candidates, not
+   Otherwise invoke `discover:journeys` by name, handing it the run dir. It
+   saves its contract as `<run_dir>/journeys.json` and replies with that path
+   and a summary: pass the saved file to step 4 as it is, and never rewrite
+   the contract from the reply. The links are then reported as candidates, not
    confirmed journeys.
    Journeys whose `status` is `trimmed` are not analyzed.
 
````

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run pytest tests/test_exposure_coupling.py -q`
Expected: `29 passed`.

- [ ] **Step 5: Run the done gate**

Run the five commands under "Done gate". Expected: all pass. Show the output.

- [ ] **Step 6: Commit**

```bash
git add discover/skills/exposure/SKILL.md tests/test_exposure_coupling.py
git commit -m "fix(discover): exposure hands discover:journeys the run dir and reads the saved journeys.json (#145)"
```

---

### Task 4: `integration-test-plan` names every saved file, and Phase 6 reads them

**Files:**
- Modify: `test-integration/skills/integration-test-plan/SKILL.md` (sections "Phase 3 — Parallel discovery" and "Phase 6 — Synthesis")
- Modify: `test-integration/skills/conventions/SKILL.md`, `test-integration/skills/critique/SKILL.md`, `test-integration/skills/state/SKILL.md` (new "Output location" section before "Procedure"; last "Procedure" step)
- Test: `tests/test_itest_coupling.py`

**Closes:** item 2.

**Behavior.**

- "Phase 3": the table's third column becomes "Saved in the run dir" and names `topology.json`, `personas.json` and `journeys.json`, `conventions.json`, `critique.json`, `state.json`. The paragraph after it says each skill saves its contract under that name, the subagent replies with the path and a short summary, Phase 5 reads `personas.json` and `journeys.json`, and Phase 6 reads the other four, with the file tools, in the main session. The no-subagent fallback saves the same files.
- "Phase 6": a paragraph before the nine steps says to read the four files and which contract holds `standup_notes`, `integration_separation`, the state affordances and the critique verdicts.
- `conventions`, `critique` and `state` each gain: "Handed a run dir, save the contract as `<run_dir>/<name>.json` and reply with the path and the summary. Otherwise emit the contract as your reply (or save it to the session scratchpad when it is large). Never write into the target repo." Their final "Procedure" step points at it.
- Phrases `tests/test_itest_coupling.py` already pins in "Phase 3" stay: `save`, `path and a short summary`, `Phase 5 reads`, and `discover:personas` before `discover:journeys`.

- [ ] **Step 1: Write the failing tests**

Apply this diff to `tests/test_itest_coupling.py` (two tests inserted before `test_approved_journeys_wording_is_gone`):

````diff
--- a/tests/test_itest_coupling.py
+++ b/tests/test_itest_coupling.py
@@ -99,6 +99,29 @@
         self.assertIn("path and a short summary", phase3)
         self.assertIn("Phase 5 reads", phase3)
 
+    def test_phase3_names_every_saved_file_and_phase6_reads_them(self):
+        text = PLAN.read_text(encoding="utf-8")
+        phase3 = " ".join(text[text.index("## Phase 3") : text.index("## Phase 4")].split())
+        for name in ("topology", "personas", "journeys", "conventions", "critique", "state"):
+            with self.subTest(phase=3, name=name):
+                self.assertIn(f"`{name}.json`", phase3)
+        self.assertIn("Phase 6 reads", phase3)
+        intro = text[text.index("## Phase 6") :].split("1. **Boundary selection.**", 1)[0]
+        intro = " ".join(intro.split())
+        for name in ("topology", "conventions", "critique", "state"):
+            with self.subTest(phase=6, name=name):
+                self.assertIn(f"`<run_dir>/{name}.json`", intro)
+        self.assertIn("with the file tools", intro)
+
+    def test_itest_discovery_skills_save_to_a_handed_run_dir(self):
+        for name in ("conventions", "critique", "state"):
+            with self.subTest(skill=name):
+                path = REPO / "test-integration" / "skills" / name / "SKILL.md"
+                text = " ".join(path.read_text(encoding="utf-8").split())
+                self.assertIn(f"Handed a run dir, save the contract as `<run_dir>/{name}.json`", text)
+                self.assertIn("Never write into the target repo", text)
+                self.assertLess(text.index("## Output location"), text.index("## Procedure"))
+
     def test_approved_journeys_wording_is_gone(self):
         self.assertNotIn("approved journeys", PLAN.read_text(encoding="utf-8"))
 
````

- [ ] **Step 2: Run the tests and confirm the new ones fail**

Run: `uv run pytest tests/test_itest_coupling.py -q`
Expected: both new tests fail (`test_phase3_names_every_saved_file_and_phase6_reads_them` through its subtests and on `Phase 6 reads`; `test_itest_discovery_skills_save_to_a_handed_run_dir` for all three skills). The 17 older tests pass.

- [ ] **Step 3: Change `test-integration/skills/integration-test-plan/SKILL.md`**

This file may have been re-wrapped since `d1af835`. Make the same changes by content under the two headings if the diff does not apply as written.

````diff
--- a/test-integration/skills/integration-test-plan/SKILL.md
+++ b/test-integration/skills/integration-test-plan/SKILL.md
@@ -70,28 +70,28 @@
 
 **No-subagent fallback:** If your harness cannot dispatch subagents (no Task
 tool), run the five phase discoveries yourself, sequentially, following the
-same instructions and returning the same contracts you would have handed
-each subagent.
+same instructions and saving the same files in the run dir.
 
 Dispatch five subagents concurrently, one per phase, each handed the `stack` contract,
 the path of the saved `docs` contract, and the run dir:
 
-| Subagent | Invokes | Returns |
+| Subagent | Invokes | Saved in the run dir |
 |---|---|---|
-| topology | `discover:topology` | topology contract |
-| journeys | invokes `discover:personas`, then `discover:journeys` handed the personas contract | personas and journeys contracts |
-| conventions | `test-integration:conventions` | conventions contract |
-| critique | `test-integration:critique` | critique contract |
-| state | `test-integration:state` | state contract |
+| topology | `discover:topology` | `topology.json` |
+| journeys | invokes `discover:personas`, then `discover:journeys` handed the personas contract | `personas.json` and `journeys.json` |
+| conventions | `test-integration:conventions` | `conventions.json` |
+| critique | `test-integration:critique` | `critique.json` |
+| state | `test-integration:state` | `state.json` |
 
 Instruct each to invoke its skill **by name**, handed the run dir, and to ask each
-discover skill it invokes for its schema path. Each subagent saves
-its contracts there (`personas.json` and `journeys.json` for the journeys subagent) and
+discover skill it invokes for its schema path. Each skill saves its contract in the run
+dir under the file name in the table, and the subagent
 replies with the path and a short summary, never the contract text: the contracts are
 too large to pass through a conversation. The reply also carries
 the schema path each discover skill reported, and the main session keeps it for the Run
-report step. Phase 5 reads the saved personas and journeys files from the run dir with
-the file tools, in the main session.
+report step. Phase 5 reads the saved `personas.json` and `journeys.json`, and Phase 6 reads
+the saved `topology.json`, `conventions.json`, `critique.json` and `state.json`, from the
+run dir with the file tools, in the main session.
 
 If `conventions` and `critique` disagree about which tests are integration tests,
 report the disagreement in the plan. Do not silently pick a side.
@@ -171,6 +171,12 @@
 discovery.
 
 ## Phase 6 — Synthesis
+
+Before step 1, read `<run_dir>/topology.json`, `<run_dir>/conventions.json`,
+`<run_dir>/critique.json` and `<run_dir>/state.json` with the file tools, in the main
+session. `standup_notes` is in the topology contract, `integration_separation` in the
+conventions contract, the state affordances in the state contract, and the verdicts the
+gap map uses in the critique contract.
 
 Work through these nine steps in order, presenting each and checking before moving on.
 
````

- [ ] **Step 4: Change the three discovery skills**

`test-integration/skills/conventions/SKILL.md`:

````diff
--- a/test-integration/skills/conventions/SKILL.md
+++ b/test-integration/skills/conventions/SKILL.md
@@ -33,6 +33,12 @@
 Never invoke `discover`'s inventory script by path. Inventory data reaches this
 plugin only through the `stack` contract.
 
+## Output location
+
+Handed a run dir, save the contract as `<run_dir>/conventions.json` and reply with the path
+and the summary. Otherwise emit the contract as your reply (or save it to the session
+scratchpad when it is large). Never write into the target repo.
+
 ## Procedure
 
 1. Identify `frameworks` from imports in the census's test files and from
@@ -49,7 +55,7 @@
 5. Collect `reusable_helpers` per "What counts as a reusable helper", with real
    signatures. Downstream work reuses these instead of inventing parallel fixtures.
 6. Record `convention_gaps` — anything a newcomer would get wrong.
-7. Emit the contract, then a short prose summary.
+7. Emit the contract as Output location says, then a short prose summary.
 
 ## Rules
 
````

`test-integration/skills/critique/SKILL.md`:

````diff
--- a/test-integration/skills/critique/SKILL.md
+++ b/test-integration/skills/critique/SKILL.md
@@ -34,6 +34,12 @@
 ones you believe are, and say which files you added or excluded and why — the caller
 reports the disagreement rather than resolving it silently.
 
+## Output location
+
+Handed a run dir, save the contract as `<run_dir>/critique.json` and reply with the path
+and the summary. Otherwise emit the contract as your reply (or save it to the session
+scratchpad when it is large). Never write into the target repo.
+
 ## Procedure
 
 1. Select the integration and e2e test files. If there are none, emit an empty
@@ -51,7 +57,7 @@
    assert nothing of value and duplicate nothing worth keeping.
 6. Record `systemic_issues` — patterns across three or more files. These matter more
    than individual verdicts, because they indicate the convention itself is wrong.
-7. Emit the contract, then a short prose summary leading with the misleading tests.
+7. Emit the contract as Output location says, then a short prose summary leading with the misleading tests.
 
 ## Rules
 
````

`test-integration/skills/state/SKILL.md`:

````diff
--- a/test-integration/skills/state/SKILL.md
+++ b/test-integration/skills/state/SKILL.md
@@ -33,6 +33,12 @@
 its output. If `discover` is unavailable, locate schema sources yourself using the
 tables in `references/state-and-fixtures.md`.
 
+## Output location
+
+Handed a run dir, save the contract as `<run_dir>/state.json` and reply with the path
+and the summary. Otherwise emit the contract as your reply (or save it to the session
+scratchpad when it is large). Never write into the target repo.
+
 ## Procedure
 
 1. Locate the authoritative schema source per the schema-source table. Record it on
@@ -48,7 +54,7 @@
 5. Determine `id_generation.origin` and write its `implications` for setup ordering.
 6. Assess each teardown strategy in the enum: available or not, with evidence.
 7. Record everything inferred but unconfirmed in `assumptions[]`.
-8. Emit the contract, then a short prose summary.
+8. Emit the contract as Output location says, then a short prose summary.
 
 ## Rules
 
````

- [ ] **Step 5: Run the tests and confirm they pass**

Run: `uv run pytest tests/test_itest_coupling.py tests/test_itest_contracts.py tests/test_chaos_skill.py -q`
Expected: all pass (`tests/test_itest_coupling.py` alone: `19 passed`).

- [ ] **Step 6: Run the done gate**

Run the five commands under "Done gate". Expected: all pass. Show the output.

- [ ] **Step 7: Commit**

```bash
git add test-integration/skills/integration-test-plan/SKILL.md test-integration/skills/conventions/SKILL.md \
  test-integration/skills/critique/SKILL.md test-integration/skills/state/SKILL.md tests/test_itest_coupling.py
git commit -m "fix(test-integration): integration-test-plan names every saved contract file and Phase 6 reads them (#145)"
```

---

## Review checklist (for the task reviewer)

- Definition of Done A: the five done-gate commands were run after each task and their output is shown.
- Task 1: `cmp` shows the two `contractrefs.py` files identical; the fail-before output (`2 failed, 82 passed`) and the pass-after output are both in the report; a present `null` still reads `expected array` or `expected string`.
- Task 2: both sensitivity checks were run and reverted; `git diff` shows no leftover temporary edit.
- Task 3: step 2 of the exposure skill is untouched; the phrases `nothing is written into the target` and `docs/journeys.md` are still present.
- Task 4: the three skills still say they never write into the target repo; no schema or contract changed.
- No file outside each task's list changed; no version moved.

## Follow-ups for the main session (not part of this plan)

- This plan lives in the session scratchpad. Copy it to `docs/superpowers/plans/2026-12-04-discover-deferred-minors-145.md` on the work branch before dispatching.
- File one follow-up issue for the two "Same pattern elsewhere" entries (`discover:synthesize` has no save clause for `synthesis.json`, so exposure step 2 and chaos-plan step 2 still rewrite its reply; `report/scripts/runreport/apis.py` says "expected array" for an absent `workflows`).
- No question for Eric.

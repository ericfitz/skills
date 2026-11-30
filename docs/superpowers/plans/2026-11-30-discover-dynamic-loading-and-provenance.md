# discover: dynamic-loading sites and scan provenance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close ericfitz/skills#55 (scan confidence carried through the merge into the `synthesis` contract and stated by `dependency-report`) and ericfitz/skills#56 (dynamic-loading sites recorded with `file:line` so a dynamically loaded package yields a `presence` health condition).

**Architecture:** #55: `merge_envelopes` adds `provenance` beside `categories`; it rides through `depgraph.py` as part of `inventory`; the `synthesis` schema admits it; five skills write `scan`; `dependency-report` states non-`high` confidence. #56: `depscanlib/source.py` emits `findings.dynamic_loads`; `package` records `details.loading_sites`; `depgraphlib/health.py` turns a loading site into a `presence` condition.

**Tech Stack:** Python stdlib only (scripts run via `uv run --script` or `python3`), `unittest.TestCase` tests run by pytest, the repo's stdlib JSON-schema validator (`discover/scripts/validate.py`).

**Spec:** `docs/superpowers/specs/2026-11-30-discover-dynamic-loading-and-provenance-design.md`. Read it first; it is authoritative where this plan is terse. Decision ids (H1, A1-A20) refer to it. Line numbers were checked against `main` at `30862c6`; if a cited line has moved, find the quoted text with `rg -n` rather than trusting the number.

## Global Constraints

- **Done gate, every task, before claiming done:**
  `uv run ruff check . && uv run ruff format --check . && uv run pytest -q && uv run scripts/gen_codex_manifests.py --check && bash scripts/verify-marketplace.sh`
  The full pytest run takes about 190 seconds (1428 tests when this plan was written). Run it in the background with a long timeout; do not use the default 120-second foreground limit.
- `uv run` everything. Never call `python`, `pytest` or `ruff` directly.
- **No version changes** (H1, A5): `contract_version` stays `1.0.0` in every schema and example, `depscanlib.VERSION` stays `1.3.0`, no `plugin.json` changes.
- Scripts stay stdlib-only and runnable both as `uv run --script X.py` and `python3 X.py`.
- Static and read-only: nothing added here executes, resolves, or loads anything from the target.
- **Banned substrings in schema files** (`tests/test_dependency_model_contracts.py:273`, `:282`): `criticality`, `severity`, `blast_radius`, `remediation`, `recommendation`, `risk_score`, `priority`, `measured`, `observed_latency`, `reachable`, `resolved_ip`, `ping`, `probe_result`. `ping` also matches "mapping", "skipping", "keeping", "shipping". Write "precedence", not "priority".
- **Banned words in the eight dependency SKILL.md files** unless the same line disclaims them (`tests/test_dependency_model_coupling.py:169-204`): `criticality`, `blast radius`, `remediation`, `monitoring gap`, `chaos test`, `rank`/`ranks`/`ranking`/`ranked`.
- **Phrases that must survive** in the skills: "no line number" in `package` (`coupling.py:221-223`); "fail independently while the process is up", "not by `lifecycle`", "bundled", "dynamically loaded", "loading site" in `synthesize` (`coupling.py:266-275`); "read-only", "no declaration was found", "confirmed absent", "failed", "legitimate finding" in all eight (`coupling.py:148-167`).
- Tests: flat `tests/`, `unittest.TestCase`, `sys.path.insert` of `discover/scripts` as in `tests/test_depgraph_merge.py:6-7`. Phrase tests use `assert_phrase_in` / `collapse_ws` from `tests/test_dependency_model_coupling.py:34-53`.
- **Every new phrase test compares lowercased, whitespace-collapsed text** (`body(...).lower()` with `assert_phrase_in`, as `coupling.py:150-159` does; in the references test file, `" ".join(text.split()).lower()`, as `references.py:169` does). The phrases quoted in this plan are the needles; lowercase them. A raw `assertIn` / `assertNotIn` on wrapped prose passes or fails for the wrong reason.
- American English. Conventional-commit messages ending with the session's attribution lines. Work on a branch; never open a pull request.
- Tasks 1-4 are #55 and Tasks 5-9 are #56. Run them in order: later tasks edit files earlier ones leave behind (`synthesis.example.json`, the two test files, three SKILL.md files, `docs/ARCHITECTURE.md`, `README.md`).

## Review Focus

1. A `scan` that is present but malformed (`"medium"`, a bare string, `{}`, a list) must exit 2 with a message, never a traceback and never a silent `null`. → Task 1.
2. `high` plus a not-stated envelope for one category must give `null`, not `high`. → Task 1 `test_least_confident_envelope_wins`.
3. No argument text may enter the scan index: `DriverManager.getConnection(url, "u", "hunter2")` must leave no `hunter2` in the findings. → Task 5.
4. `require("express")` and `import("./x.js")` are not sites; `x.require(n)` and `require.resolve(n)` are not sites. → Task 5.
5. A `build` package with a loading site gives no condition; a `run` package with a loading site and no anchor link is in `unattached`, not dropped. → Task 7.
6. The bundled library in the fixture is linked to the same component as the dynamic one, so the loading site is the only difference. → Task 8.
7. A missing `provenance` and a missing `findings.dynamic_loads` key are both "not recorded" states in the prose, never read as `high` or as "none". → Tasks 3 and 6.

---

## Part 1 — scan provenance (#55)

### Task 1: `merge_envelopes` carries per-category confidence

**Files:**
- Modify: `discover/scripts/depgraphlib/merge.py`
- Modify: `discover/scripts/depgraph.py` (new `except`, docstring exit-code list)
- Test: `tests/test_depgraph_merge.py`, `tests/test_depgraph_cli.py`

**Interfaces:**
- Produces: `merge_envelopes(envelopes) -> {"categories": {...}, "provenance": {<category>: {"confidence": "high" | "partial" | "low" | None}}}`, one `provenance` entry per key in `categories`. `InvalidProvenanceError(ValueError)` exported from `depgraphlib.merge`.
- Rule (A14): an envelope states `scan["confidence"]`; a missing `scan` key or `scan: None` is not stated (`None`). Order, weakest first: `low`, `partial`, `None`, `high`. The weakest wins.

- [ ] **Step 1: Write failing tests** in `tests/test_depgraph_merge.py`. Extend the `env` helper (`:12-17`) with a keyword `scan` whose default is a sentinel meaning "omit the key".
  - `test_provenance_has_one_entry_per_category`: two categories in, `sorted(out["provenance"]) == sorted(out["categories"])`.
  - `test_confidence_is_carried_from_scan`: for each of `high`, `partial`, `low`, `scan={"scan_version": "1.3.0", "confidence": c}` gives `out["provenance"]["service"] == {"confidence": c}`.
  - `test_missing_scan_and_null_scan_are_not_stated`: both give `{"confidence": None}`.
  - `test_least_confident_envelope_wins`: two envelopes for `service`, tried in both orders, for the pairs `(high, partial) -> partial`, `(partial, low) -> low`, `(high, low) -> low`, `(high, None) -> None`, `(None, partial) -> partial`, `(None, low) -> low`, `(high, high) -> high`.
  - `test_unrecognized_scan_is_rejected`: `scan` of `{"scan_version": "1.3.0", "confidence": "medium"}`, `"high"`, `{}`, `{"scan_version": "1.3.0"}`, `[]` each raise `InvalidProvenanceError`; the message contains `service` and the `repr` of the offending value.
  - `test_confidence_is_independent_of_status`: a `failed` category with `low` keeps both.
  - `test_one_envelope_confidence_applies_to_each_of_its_categories`.
  In `tests/test_depgraph_cli.py` add a class using the same temp-file pattern as `UsedByErrorsTest.run_with` (`:55-73`):
  - `test_invalid_scan_provenance_exits_2`: code 2; `json.loads(err)["error"]` contains `invalid scan provenance` and `service`.
  - `test_provenance_reaches_the_document`: `json.loads(out)["inventory"]["provenance"] == {"service": {"confidence": "partial"}}`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_depgraph_merge.py tests/test_depgraph_cli.py`. Expected: the new tests FAIL (`KeyError: 'provenance'`, `ImportError` for `InvalidProvenanceError`).
- [ ] **Step 3: Implement** in `merge.py`:
  - `CONFIDENCE_ORDER = ("low", "partial", None, "high")` and a helper `_stated_confidence(envelope)` that returns `None` for a missing or `None` `scan`, raises `InvalidProvenanceError` unless `scan` is a dict whose `confidence` is one of the three strings, and otherwise returns it. The message names `sorted(envelope.get("categories") or {})` and the value.
  - In the loop at `:25-37`, track the weakest confidence per category by index in `CONFIDENCE_ORDER`. Return `{"categories": categories, "provenance": {name: {"confidence": c}}}`.
  - Update the module and function docstrings: the precedence rule, and that it mirrors `failed` never being downgraded (`:30-31`).
  In `depgraph.py`: import the error, add `except InvalidProvenanceError as exc:` beside the `MixedProvenanceError` handler (`:81-84`) emitting `{"error": f"invalid scan provenance: {exc}"}` and returning 2, and add the case to the exit-code docstring (`:19-30`).
- [ ] **Step 4: Run** the done gate. Expected: all pass. `tests/test_depgraph_health.py` builds envelopes with no `scan` (`:38-40`) and must still pass unchanged.
- [ ] **Step 5: Commit** `feat(discover): carry scan confidence through the envelope merge (#55)`.

### Task 2: `synthesis` schema admits `inventory.provenance`; worked example shows a non-`high` case

**Files:**
- Modify: `discover/references/contracts/synthesis.schema.json` (inside `inventory.properties`, after `categories`, `:42-53`)
- Modify: `discover/references/contracts/examples/synthesis.example.json`
- Test: `tests/test_dependency_model_contracts.py` (`TestSynthesisContract`, `:319-390`)

**Interfaces:**
- Consumes: the `provenance` shape from Task 1.
- Produces: optional `inventory.provenance`, `additionalProperties: false`, one optional property for each of `config`, `network`, `package`, `platform`, `security`, `service`, each exactly:
  `{ "type": "object", "additionalProperties": false, "required": ["confidence"], "properties": { "confidence": { "enum": ["high", "partial", "low", null] } } }`
  `inventory.required` stays `["categories"]`. There is no `$defs` support (`discover/scripts/validate.py:45-46`), so the object is repeated six times (A18).

- [ ] **Step 1: Write failing tests** in `TestSynthesisContract`:
  - `test_inventory_provenance_is_optional_and_pinned`: `"provenance"` not in `inventory["required"]`; `sorted(provenance["properties"]) == CATEGORIES`; `provenance["additionalProperties"] is False`; each entry has `additionalProperties` `False`, `required == ["confidence"]`, and `confidence` enum `["high", "partial", "low", None]`.
  - `test_provenance_rejects_unknown_category_and_unknown_confidence`: starting from the example, `validate(..., base_dir=CONTRACTS)` returns errors for an added `"servcie"` key, for `"confidence": "medium"`, and for an entry with no `confidence`; returns `[]` when `provenance` is deleted.
  - `test_example_demonstrates_a_non_high_confidence`: `set(provenance) == set(inventory["categories"])` and at least one confidence is not `"high"`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_dependency_model_contracts.py -k Synthesis`. Expected: the three new tests FAIL.
- [ ] **Step 3: Edit the schema.** Description for `provenance` (check it against the banned list): "Scan confidence per category, carried from each discovery envelope's scan.confidence by depgraph.py. When several envelopes populate one category the least confident value wins, in the order low, partial, null, high -- so high survives only when every envelope stated high. null means no envelope stated a confidence for the category. An absent entry, or an absent provenance object, means not recorded; a consumer must never read either as high."
- [ ] **Step 4: Edit the example.** Add inside `inventory`, after `categories`: `"provenance": { "service": { "confidence": "partial" }, "network": { "confidence": "partial" }, "package": { "confidence": null } }` (A17). Add one entry to the `network` category's `assumptions` (currently `[]`): claim "no outbound endpoint is declared in the Rust sources", why_unconfirmed "the shared scan skipped 3 rust files for env_refs and resilience_calls (coverage.skipped), so its confidence is partial". Do not touch `graph` or `health` (A20). `test_example_graph_is_what_build_graph_actually_produces` (`:370-375`) must still pass: `build_graph` reads only `categories`.
- [ ] **Step 5: Run** the done gate. Expected: all pass.
- [ ] **Step 6: Commit** `feat(discover): synthesis contract carries per-category scan confidence (#55)`.

### Task 3: skills write `scan`, carry it, and state non-`high` confidence

**Files:**
- Modify: `discover/skills/service/SKILL.md` (`:48-50`), and `config`, `security`, `platform`, `network` `SKILL.md` (`:45-47` in each)
- Modify: `discover/skills/synthesize/SKILL.md` (step 2 `:56-70`, step 5 `:150-152`, step 6 `:154-164`)
- Modify: `discover/skills/dependency-report/SKILL.md` (`:46-48`, `:53-66`, `:67-75`, `:139-141`, `:143-156`)
- Test: `tests/test_dependency_model_coupling.py`

**Interfaces:**
- Consumes: `inventory.provenance` (Tasks 1-2); the scan index's `scan_version` and `coverage.confidence` (`discover/scripts/depscanlib/report.py:27-37`, `:61`, `:74`).
- Produces: prose only. No frontmatter changes.

- [ ] **Step 1: Write failing tests** in a new class `TestScanConfidenceIsCarriedAndStated`:
  - `test_scan_reading_skills_copy_scan_from_the_index`: for `service`, `config`, `security`, `platform`, `network`: `assert_phrase_in` for "`scan_version`", "`coverage.confidence`", and "copied unchanged".
  - `test_synthesize_carries_provenance_unchanged`: "`inventory.provenance`", "never raise a confidence", "invalid scan provenance".
  - `test_report_states_non_high_confidence`: "`inventory.provenance`", "not `high`", "not recorded", "never present a low-confidence result as settled", "none found".
- [ ] **Step 2: Run** `uv run pytest -q tests/test_dependency_model_coupling.py`. Expected: the three new tests FAIL.
- [ ] **Step 3: Edit the five discovery skills.** After "Copy the scan's `target` and `ref` into the envelope unchanged." add: "Set the envelope's `scan` to the index's `scan_version` and its `coverage.confidence`, both copied unchanged: `{"scan_version": ..., "confidence": ...}`. Read them from `<run_dir>/depscan.json`, never from the example, and never raise or lower the confidence yourself."
- [ ] **Step 4: Edit `synthesize`.**
  - Step 2: say `inventory` now includes `provenance` (each category's scan confidence, merged so the least confident envelope wins) and that it is taken unchanged with the rest of `inventory` — never raise a confidence. Add: if `depgraph.py` exits 2 with `invalid scan provenance`, the named envelope's `scan` is malformed; correct it in the saved envelope from `<run_dir>/depscan.json` (`scan_version`, `coverage.confidence`) and re-run.
  - Step 5: `status` and `inventory.provenance` are both carried through unchanged.
  - Step 6 prose summary: also name every category whose scan confidence is not `high`.
- [ ] **Step 5: Edit `dependency-report`.**
  - Provenance bullet: add the scan confidence of every category whose `inventory.provenance.<cat>.confidence` is not `high` — `partial`, `low`, or not recorded.
  - Inventory summary bullet: a category whose confidence is not `high` opens with it and with the statement that the list may be incomplete; an empty list from such a scan is "none found", never "none".
  - Health definitions bullet: when any category is not `high`, state that the conditions come from an inventory with those categories and that a missing condition is not evidence that none exists.
  - Rules: add "A missing `inventory.provenance`, a missing entry, or a `null` confidence is not recorded, and is never read as `high`. Never present a low-confidence result as settled."
  - Step 6 summary: add the categories whose confidence is not `high`.
- [ ] **Step 6: Run** the done gate. Expected: all pass, including the banned-word test.
- [ ] **Step 7: Commit** `feat(discover): skills write, carry and state scan confidence (#55)`.

### Task 4: derived documents for #55

**Files:**
- Modify: `discover/references/running-discovery.md` (`:136-148`, "How the six envelopes merge")
- Modify: `docs/ARCHITECTURE.md` (`:191`, `:192`, paragraph `:196-209`)
- Modify: `README.md` (the `synthesize` and `dependency-report` bullets under `### discover`)
- Test: `tests/test_dependency_model_coupling.py`, `tests/test_dependency_model_references.py`

- [ ] **Step 1: Write failing tests.**
  - `TestRunningDiscovery.test_documents_the_merge_precedence_rules` (references file): with whitespace collapsed (the sentence wraps across lines `:142-143` today), the text contains "least confident" and "`failed`", and no longer contains "No conflict resolution is needed".
  - Coupling: `test_architecture_and_readme_mention_scan_confidence`: the `ARCHITECTURE.md` catalog row for `dependency-report` (select it the way `coupling.py:360-365` does) contains "scan confidence" and still contains `--out`; the README bullet that starts with `- **dependency-report**` contains "scan confidence".
- [ ] **Step 2: Run** both test files. Expected: the new tests FAIL.
- [ ] **Step 3: Edit.** `running-discovery.md`: the merge is still a key union; when two envelopes do populate one key, `status` `failed` is never downgraded and the least confident scan confidence wins (`low`, `partial`, not stated, `high`); the result is `inventory.provenance`. `ARCHITECTURE.md`: the `synthesize` row and the paragraph say the merge carries each category's scan confidence into `inventory.provenance`; the `dependency-report` row says it states any scan confidence that is not `high`. No graph edge changes, so do not re-render the Mermaid diagram. `README.md`: the same two facts, one clause each.
- [ ] **Step 4: Run** the done gate. Expected: all pass (`test_readme_documents_the_plugin`, `coupling.py:315-322`, still needs "Ten plugins" and `**<skill>**`).
- [ ] **Step 5: Commit** `docs(discover): document scan-confidence provenance (#55)`.

---

## Part 2 — dynamic-loading sites (#56)

### Task 5: the shared scan emits `findings.dynamic_loads`

**Files:**
- Modify: `discover/scripts/depscanlib/source.py`
- Modify: `discover/scripts/depscanlib/report.py` (`EMPTY_FINDINGS`, `:15-24`)
- Create: `discover/references/dynamic-loading-signatures.md`
- Modify: `discover/references/resilience-signatures.md` (`:9-12`, `:114-124`: pointer only)
- Test: `tests/test_depscan_source.py`, `tests/test_depscan_cli.py`, `tests/test_dependency_model_references.py`

**Interfaces:**
- Produces: `scan_source(root, paths) -> ({"env_refs": [...], "resilience_calls": [...], "dynamic_loads": [...]}, skipped)`. Each record is exactly `{"kind", "call", "file", "line", "language"}`; `build_scan` adds `path_class`. No argument text (A2).
- Produces: `DYNAMIC_LOAD_PATTERNS`, a dict of language to `[(compiled pattern with one capture group for the callee, kind)]`:

```python
_PLAIN_LITERAL = r"""(?:"[^"\n]*"|'[^'\n]*'|`[^`$\n]*`)"""


def _computed_call(name):
    """`name(` whose argument is not one plain string literal on the same line."""
    return re.compile(r"(?<![.\w$])(" + name + r")\((?!\s*" + _PLAIN_LITERAL + r"\s*\))\s*[^\s)]")


DYNAMIC_LOAD_PATTERNS = {
    "python": [
        (re.compile(r"\b(importlib\.import_module|__import__)\("), "dynamic-import"),
        (re.compile(r"\b(CDLL|cdll\.LoadLibrary)\("), "native-library"),
    ],
    "go": [(re.compile(r"\b(plugin\.Open)\("), "native-library")],
    "js": [
        (_computed_call("require"), "dynamic-import"),
        (_computed_call("import"), "dynamic-import"),
        (re.compile(r"\b(process\.dlopen)\("), "native-library"),
    ],
    "java": [
        (re.compile(r"\b(Class\.forName)\("), "reflective-class"),
        (re.compile(r"\b(DriverManager\.(?:getConnection|registerDriver))\("), "jdbc-driver"),
    ],
    "c": [(re.compile(r"\b(dlopen)\("), "native-library")],
}
DYNAMIC_LOAD_PATTERNS["ts"] = DYNAMIC_LOAD_PATTERNS["js"]
DYNAMIC_LOAD_PATTERNS["kotlin"] = DYNAMIC_LOAD_PATTERNS["java"]
DYNAMIC_LOAD_PATTERNS["cpp"] = DYNAMIC_LOAD_PATTERNS["c"]
```

  These patterns were run against the sample lines in Step 1 while the spec was written; all behaved as listed.
- `SOURCE_LANGUAGES` is unchanged. Java, Kotlin, C and C++ files stay counted in `skipped` (A1). `SKIP_REASON` becomes `"env_refs and resilience_calls scanning covers go, js, python, and ts only"` (A4).

- [ ] **Step 1: Write failing tests** in `tests/test_depscan_source.py`, new class `TestDynamicLoads` (use the existing `scan` helper, `:16-20`):
  - `test_record_shape`: `{"app/plugins.py": 'import importlib\n\nmod = importlib.import_module("acme_plugins.csv")\n'}` gives exactly `[{"kind": "dynamic-import", "call": "importlib.import_module", "file": "app/plugins.py", "line": 3, "language": "python"}]`.
  - `test_python_forms`: `__import__(name)` → `dynamic-import`; `ctypes.CDLL("libfoo.so")` and `ctypes.cdll.LoadLibrary(path)` → `native-library`; a bare `import importlib` → nothing.
  - `test_go_plugin_open`: `plugin.Open("auth.so")` → `native-library`; `myplugin.Open("x")` → nothing.
  - `test_js_computed_require_and_import`: sites for `require(name)`, `require("./plugins/" + name)`, ``require(`./plugins/${name}`)``, `await import(path)`, `process.dlopen(module, filename)`; on `const x = require("a"); const y = require(b);` exactly one record.
  - `test_js_static_forms_are_not_sites`: nothing for `require("express")`, `require('express')`, ``require(`express`)``, `require( 'express' )`, `import("./static.js")`, `require.resolve(name)`, `loader.require(name)`, and a line ending in `require(`.
  - `test_typescript_is_scanned_like_javascript`.
  - `test_jvm_and_c_sites_are_found_and_still_reported_skipped`: `Main.java` with `Class.forName("org.postgresql.Driver");` → `reflective-class`; `Db.kt` with `DriverManager.getConnection(url)` → `jdbc-driver`; `DriverManager.registerDriver(...)` → `jdbc-driver`; `loader.c` with `dlopen("libfoo.so", RTLD_NOW)` → `native-library`; `my_dlopen(x)` → nothing; `skipped` still lists `java`, `kotlin` and `c` with their counts.
  - `test_no_argument_text_is_recorded`: `Db.java` with `DriverManager.getConnection(url, "user", "hunter2");` — `json.dumps(findings)` contains neither `hunter2` nor `user"`; every record's key set is exactly the five keys.
  - `test_out_of_scope_language_yields_no_dynamic_loads`: `main.rs` containing `dlopen(` → `[]`.
  - `test_sorted_by_file_then_line`: pass an unsorted `paths` list directly, as `test_findings_are_sorted_by_file_then_line` does (`:131-139`).
  - Update the pinned reason at `:188` to the new `SKIP_REASON`.
  In `tests/test_depscan_cli.py`: add `"dynamic_loads"` as the first entry of `FINDING_KEYS` (`:20-29`, the list is sorted), and `test_dynamic_loads_carry_path_class`: `app/plugins.py` → `first-party`, `tests/test_x.py` → `test`. The two `"1.3.0"` pins (`:56`, `:107`) stay.
  In `tests/test_dependency_model_references.py`: `TestDynamicLoadingSignaturesMatchCode`, modeled on `TestResilienceSignaturesMatchCode` (`:94-124`): parse each `## <language>` table (three columns: pattern, `call`, `kind`) from the new reference; keep one sample line per row in the test; assert each sample yields exactly that `(call, kind)` from `DYNAMIC_LOAD_PATTERNS[lang]`; assert every pattern is hit by some row; assert the documented language headings cover every distinct pattern list. Add the file to `TestReferencesExist`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_depscan_source.py tests/test_depscan_cli.py tests/test_dependency_model_references.py`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** In `source.py`: add the table above; add `_scan_dynamic_loads(root, path, language, out)` appending one record per match per line (`call` is `match.group(1)`); call it from `_scan_file` for the four source languages and, in `scan_source`'s `elif suffix in OTHER_LANGUAGES` branch (`:188-189`), for a language present in `DYNAMIC_LOAD_PATTERNS` — after counting it as unscanned. Do not read a file twice for the source languages. Update the module docstring (`:1-7`) and `scan_source`'s docstring. In `report.py`: add `"dynamic_loads"` to `EMPTY_FINDINGS`.
- [ ] **Step 4: Write** `discover/references/dynamic-loading-signatures.md`: what `findings.dynamic_loads` is and its record shape; one table per language (`## Python`, `## Go`, `## TypeScript / JavaScript`, `## Java / Kotlin`, `## C / C++`) with columns Pattern, `call`, `kind`; that arguments are never recorded and why; that matching is line-based, so a multi-line call and a call inside a comment are a silent miss and a possible false match respectively; that Java, Kotlin, C and C++ are matched for this finding only and stay in `coverage.skipped`; how `package` attributes a site (pointer to its SKILL.md); and that no site found never means a package is confirmed bundled. State that this page is the spec for `DYNAMIC_LOAD_PATTERNS` and the two are kept in step. In `resilience-signatures.md`, add one sentence to the intro (`:9-12`) and one to "The D9 boundary" (`:114-124`): `findings.dynamic_loads` is matched in its own language set, documented in `dynamic-loading-signatures.md`. Do not add a `## ` heading or a table there; `TestResilienceSignaturesMatchCode` parses them.
- [ ] **Step 5: Run** the done gate. Expected: all pass.
- [ ] **Step 6: Commit** `feat(discover): shared scan records dynamic-loading sites (#56)`.

### Task 6: `package` contract, example and skill record loading sites

**Files:**
- Modify: `discover/references/contracts/package.schema.json` (`details.properties`, `:21-37`; top-level `description`, `:4`)
- Modify: `discover/references/contracts/discovery.schema.json` (`scan` description only, `:33`)
- Modify: `discover/references/contracts/examples/package.example.json`
- Modify: `discover/references/contracts/examples/synthesis.example.json` (`provenance.package` only)
- Modify: `discover/skills/package/SKILL.md`
- Test: `tests/test_dependency_model_contracts.py`, `tests/test_dependency_model_coupling.py`

**Interfaces:**
- Consumes: `findings.dynamic_loads` and `DYNAMIC_LOAD_PATTERNS` (Task 5); the `scan`-writing rule (Task 3).
- Produces: optional `details.loading_sites`:
  `{ "type": "array", "items": { "type": "object", "additionalProperties": false, "required": ["kind", "evidence"], "properties": { "kind": { "enum": ["dynamic-import", "native-library", "reflective-class", "jdbc-driver"] }, "evidence": { "type": "array", "minItems": 1, "items": { "type": "string" } } } } }`
  with descriptions saying: sites where first-party code loads this package at run time, from the shared scan's `findings.dynamic_loads`; `evidence` is `file:line`; an absent or empty list means no site was tied to this package, never that it is confirmed statically linked.

- [ ] **Step 1: Write failing tests.** Contracts file, new class `TestPackageLoadingSites`:
  - `test_schema_is_pinned`: `loading_sites` not in `details["required"]`; item `additionalProperties` `False`; `required == ["kind", "evidence"]`; the `kind` enum as above; `evidence` `minItems == 1`.
  - `test_kinds_match_the_scanner`: the enum as a set equals `{kind for patterns in DYNAMIC_LOAD_PATTERNS.values() for _, kind in patterns}`.
  - `test_malformed_sites_fail_validation`: from the example, an unknown `kind`, a site without `evidence`, `evidence: []`, and an extra property each produce errors.
  - `test_example_shows_a_loading_site`: some dependency has non-empty `loading_sites`; every site evidence matches `.+:\d+$`; that dependency's own `evidence` items do not; its `related_ids` has a `component:` id; the envelope's `scan` is an object with `scan_version` and `confidence`.
  - `test_scan_is_no_longer_documented_as_null_for_package`: the `discovery.schema.json` text does not contain "null for the package category".
  Coupling file, new class `TestPackageRecordsLoadingSites`:
  - `assert_phrase_in` on `package`: "`findings.dynamic_loads`", "`details.loading_sites`", "`path_class: first-party`", "never invent", "dynamic-loading-signatures.md", "`scan_version`", "`coverage.confidence`"; `assert_phrase_not_in`: "`scan: null`".
- [ ] **Step 2: Run** both test files. Expected: the new tests FAIL.
- [ ] **Step 3: Edit the schemas.** Add `loading_sites`. Extend the `package.schema.json` description: evidence is a file path, and `details.loading_sites[].evidence` is the one place this category carries `file:line`. In `discovery.schema.json:33`, replace "null for the package category, which reads syft instead" with "null only when the skill read no shared scan". Re-check both against the banned substrings.
- [ ] **Step 4: Edit the examples.** `package.example.json`: leave `dependencies[0]` untouched (pinned to `build`, `contracts.py:312-316`); set `"scan": { "scan_version": "1.3.0", "confidence": "partial" }`; append a second dependency `package:acme-plugins-1.2.0` (name `acme-plugins`, `lifecycle` `run`, `evidence` `["worker/uv.lock"]`, `related_ids` `["component:worker"]`, all four `resilience` facts `null` with `on_path` `["build"]`, python details, `loading_sites` `[{ "kind": "dynamic-import", "evidence": ["worker/plugins.py:5"] }]`); add an assumption that the computed `__import__` call at `worker/loader.py:9` names no package, so it was tied to none. `synthesis.example.json`: change `provenance.package.confidence` from `null` to `"partial"`; nothing else.
- [ ] **Step 5: Edit `package/SKILL.md`** (spec, "`package` skill"):
  - `:51-53`: the envelope's `scan` is the index's `scan_version` and `coverage.confidence`, copied unchanged, because this skill reads the shared scan's loading sites; the inventory itself still comes from syft.
  - Step 1 (`:68-70`): it also reads `findings.dynamic_loads` and `coverage.skipped`.
  - New step after step 5: keep `path_class: first-party` records; open each `file:line` under `scan_root`; when exactly one inventory package is plainly the one loaded, add `{kind, evidence}` to its `details.loading_sites`; never copy argument text; a computed argument or a target not in the inventory is one assumption naming the `file:line` and why; never guess, never invent a package entry. A missing `findings.dynamic_loads` key means the index predates this finding — one assumption that loading sites were not scanned, never "none". One assumption per `coverage.skipped` language that `references/dynamic-loading-signatures.md` does not list.
  - Step 7 (`:165-167`): a package with loading sites also links to the `component:` id (from `ids.json`) whose code holds the site, when one is plain; say so in an assumption when it is an inference.
  - Merge-duplicates bullet (`:151-158`): `loading_sites` is the union.
  - Rules (`:174-175`): keep the file-path rule and "no line number"; add that `details.loading_sites[].evidence` is the one exception, and that an empty `loading_sites` means no site was found — never that the package is confirmed bundled.
- [ ] **Step 6: Run** the done gate. Expected: all pass (`test_plugin_root_refs_stay_inside_this_plugin`, `coupling.py:81-87`, needs the Task 5 reference file to exist).
- [ ] **Step 7: Commit** `feat(discover): package records dynamic-loading sites (#56)`.

### Task 7: `health.py` gives a dynamically loaded package a `presence` condition

**Files:**
- Modify: `discover/scripts/depgraphlib/health.py`
- Modify: `discover/scripts/health.py` (new `except`, docstring exit codes `:16-19`)
- Test: `tests/test_depgraph_health.py`

**Interfaces:**
- Consumes: `details.loading_sites` (Task 6).
- Produces: `_loading_evidence(dep) -> list[str]` (sorted, unique `file:line` strings across the entry's sites; `[]` when none); `InvalidLoadingSiteError(ValueError)` raised when an evidence item is not a string ending in `:<digits>`, naming the package id and the value.

- [ ] **Step 1: Write failing tests**, new class `TestDynamicallyLoadedPackages`. The `dep` helper (`:22-31`) turns extra keywords into `details`, so pass `loading_sites=[{"kind": "dynamic-import", "evidence": ["app/plugins.py:14"]}]`.
  - `test_dynamic_package_yields_presence_and_bundled_yields_none`: `package:plugin` (with the site, `evidence=["pyproject.toml"]`, related `component:api`) and `package:lib` (no site, related `component:api`), `components=["api"]`. `conditions(r, "component:api") == [("presence", "package:plugin")]`; that condition has `evidence == ["app/plugins.py:14"]`, `expectation is None`, `required_for == ["component:api"]`; `r["unattached"] == []`.
  - `test_dynamic_package_linked_to_a_service_attaches_there`: related `service:pg` → `("presence", "package:driver")` among `service:pg`'s conditions.
  - `test_build_package_with_a_site_yields_nothing`: `lifecycle="build"` → no entry, not in `unattached`.
  - `test_unlinked_dynamic_package_is_unattached`: result is `{"health": [], "unattached": ["package:plugin"]}`.
  - `test_empty_loading_sites_is_bundled`: `loading_sites=[]` → nothing, not in `unattached`.
  - `test_site_evidence_is_sorted_and_deduplicated`: two sites with overlapping, unsorted evidence.
  - `test_site_evidence_without_a_line_number_is_rejected`: evidence `["app/plugins.py"]` raises `InvalidLoadingSiteError` whose message contains `package:plugin`; a `TestCli` case writes such a document and expects exit 2 with `invalid loading site` in the JSON error on stderr.
  - The existing `test_packages_build_deps_and_runtime_versions_never_contribute` (`:99-109`) and `test_shuffled_input_gives_identical_output` must pass unchanged.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_depgraph_health.py`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
  - `_kind_for` (`:31-45`): return `None` for `lifecycle == "build"` first; for `category == "package"` return `"presence"` when `_loading_evidence(dep)` is non-empty, else `None`.
  - `_neighbor_condition` (`:62-72`): for a package, `evidence = _loading_evidence(dep)`.
  - Rewrite the module docstring (`:1-16`): the "every package is treated as bundled" claim is replaced by the loading-site rule, and a package with no recorded site is still treated as bundled.
  - `scripts/health.py`: `except InvalidLoadingSiteError as exc:` emitting `{"error": f"invalid loading site: {exc}"}`, return 2. Place it after the `(OSError, json.JSONDecodeError)` handler (`:38-41`); `JSONDecodeError` is also a `ValueError`, so order matters.
- [ ] **Step 4: Run** the done gate. Expected: all pass.
- [ ] **Step 5: Commit** `feat(discover): presence condition for a dynamically loaded package (#56)`.

### Task 8: fixture pairing, scan through health

**Files:**
- Create: `tests/fixtures/dependency_model/dynamic_loading/package.json`, `tests/fixtures/dependency_model/dynamic_loading/topology.json`
- Create: `tests/test_dependency_model_dynamic_loading.py`

**Interfaces:**
- Consumes: `build_scan` (`discover/scripts/depscanlib/report.py:40`), `depgraph.main`, `derive_health`, `validate`.
- Fixture content: `topology.json` is `{"components": [{"name": "worker", "role": "background worker", "evidence": ["worker/app.py:1"]}]}`. `package.json` is a complete `discovery` envelope that validates (`contract_version` `1.0.0`, `target` `/abs/path/to/repo`, `scan` `{"scan_version": "1.3.0", "confidence": "high"}`, every required dependency field including `resilience` and the required `details` fields) with two `run` packages, both with `related_ids` `["component:worker"]` and `evidence` `["worker/uv.lock"]`: `package:acme-plugins-1.2.0` with `loading_sites` `[{"kind": "dynamic-import", "evidence": ["worker/plugins.py:5"]}]`, and `package:requests-2.32.3` with none.
- Source tree built in the test with `build_repo` (`tests/repobuilder.py`): `worker/plugins.py` whose fifth line is `    return importlib.import_module("acme_plugins." + name)` (lines 1-4: `import importlib`, blank, blank, `def load(name):`), and `worker/app.py` with `import requests`.

- [ ] **Step 1: Write the fixtures and the test.** Tasks 5-7 already implement the behavior, so this test starts green; Step 2 proves it can fail.
  - `test_fixture_envelope_is_a_valid_discovery_contract`.
  - `test_every_fixture_loading_site_is_a_first_party_scan_record`: scan the built tree; the set of `f"{file}:{line}"` over `findings["dynamic_loads"]` with `path_class == "first-party"` contains every `loading_sites[].evidence` item in the fixture. This stands in for the `package` skill's attribution step.
  - `test_dynamic_package_yields_a_condition_and_bundled_yields_none`: run `depgraph.main([package.json, "--topology", topology.json])` with stdout captured (pattern at `tests/test_depgraph_cli.py:18-27`), then `derive_health`. The only health entry is `component:worker`, with exactly one condition: `kind` `presence`, `subject_id` `package:acme-plugins-1.2.0`, `expectation` `None`, `required_for` `["component:worker"]`, `evidence` `["worker/plugins.py:5"]`. `package:requests-2.32.3` is no condition's subject. `unattached == []`.
  - `test_without_the_loading_site_there_is_no_condition`: the same envelope with `loading_sites` removed gives `health == []` — the minimal fix still holds.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_dependency_model_dynamic_loading.py`. Expected: PASS. If it fails, the defect is in Task 5, 6 or 7 — fix it there and say so in the report. Then prove the test is sensitive: temporarily change the fixture's site evidence to `worker/plugins.py:6`, run again, and confirm the second and third tests FAIL; restore the fixture and confirm PASS. Report both results.
- [ ] **Step 3: Run** the done gate. Expected: all pass.
- [ ] **Step 4: Commit** `test(discover): pin dynamically loaded versus bundled package health (#56)`.

### Task 9: `synthesize`, definitions and derived documents for #56

**Files:**
- Modify: `discover/skills/synthesize/SKILL.md` (`:113-127`, `:141-145`)
- Modify: `discover/references/definitions.md` (`:125-130`)
- Modify: `discover/skills/dependency-report/SKILL.md` (the inventory-summary bullet edited in Task 3)
- Modify: `discover/references/running-discovery.md` (`:68-82`)
- Modify: `docs/ARCHITECTURE.md` (`:185`, `:191`, paragraph `:196-209`), `README.md` (`package` and `synthesize` bullets)
- Test: `tests/test_dependency_model_coupling.py`, `tests/test_dependency_model_references.py`

- [ ] **Step 1: Write failing tests.**
  - Coupling, in `TestFailabilityRuleIsStated`: `test_synthesize_takes_the_dynamic_condition_from_the_script`: `assert_phrase_in` "`details.loading_sites`" and "never add one by hand"; `assert_phrase_not_in` "nothing in layer 1 today records one" (the sentence wraps across `:144-145`). The two existing tests in the class (`:266-275`) must still pass.
  - Coupling: `test_report_scopes_package_confidence_to_loading_sites`: `dependency-report` contains "qualifies only its loading sites" and "in place of the incomplete-list sentence".
  - Coupling: `test_architecture_and_readme_mention_loading_sites`: the `ARCHITECTURE.md` catalog row for `package` (the row whose first cell is the backticked skill name, `:185` today) contains "`depscan.py` index"; the README bullet that starts with `- **package**` contains "dynamically".
  - References, `TestDefinitions`: `test_dynamic_loading_rule_names_where_the_site_is_recorded`: `definitions.md` contains "details.loading_sites" and does not contain "nothing in layer 1 records dynamic-loading sites today" (lowercased and whitespace-collapsed: the sentence wraps across `:127-128`, so a raw substring check would pass before the edit). `TestRunningDiscovery`: the text contains "dynamic_loads".
- [ ] **Step 2: Run** both test files. Expected: the new tests FAIL.
- [ ] **Step 3: Edit `synthesize/SKILL.md`.**
  - Step 3, `presence` bullet (`:113-114`): add a dynamically loaded package — one whose `details.loading_sites` is non-empty — citing each loading site's `file:line`.
  - Step 3, "Never a condition" (`:125-127`): a package with no loading site (a bundled library self-excludes), `build` dependencies, and platform runtime versions, OS, and arch.
  - Step 4 (`:141-145`): replace the bullet. The script emits the `presence` condition for a dynamically loaded package; never add one by hand. When no package in the inventory carries a loading site, record one assumption naming the gap: every package was treated as bundled because no loading site was found or none could be tied to a package, and a site the line-based patterns do not match is not ruled out.
- [ ] **Step 4: Edit the references and documents.**
  - `definitions.md:125-130`: the site is recorded by `package` in `details.loading_sites` from the shared scan; when none is recorded, `synthesize` records an assumption instead; keep the "keep this bullet and `synthesize/SKILL.md` step 4 in step" sentence.
  - `dependency-report`: in the inventory-summary bullet, make `package` the exception to Task 3's rule. For `package`, in place of the incomplete-list sentence, say that a scan confidence that is not `high` qualifies only its loading sites; the inventory itself is syft's and is not called incomplete on that account. Still state the confidence value.
  - `running-discovery.md` "What depscan does not extract": dynamic loads split across lines, in a language `dynamic-loading-signatures.md` does not list, or through an API it does not list.
  - `ARCHITECTURE.md`: `package` Consumes gains the `depscan.py` index (dynamic-loading sites); the `synthesize` row and paragraph say a dynamically loaded package contributes a condition. No edge changes; do not re-render the diagram.
  - `README.md`: `package` records where first-party code loads a library dynamically; `synthesize` derives a condition from it.
- [ ] **Step 5: Run** the done gate. Expected: all pass.
- [ ] **Step 6: Commit** `docs(discover): dynamic-loading sites in synthesize, definitions and catalog (#56)`.

---

## After the last task

- Final whole-branch review, then report completion. Do not merge, push, or close the issues without Eric's word.
- Follow-ups to file as issues (not part of this plan): the worked example's `health[]` differs from `health.py` output (spec, Findings); whether `scan_version` should move to `1.4.0` (A5); the deferred `contract_version` bump (H1).

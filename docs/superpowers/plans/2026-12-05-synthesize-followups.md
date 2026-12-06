# Synthesize Follow-ups Implementation Plan (#154)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the 11 items of #154: every discovery contract on the `synthesize` path is saved by the skill that produced it, `chaos-plan` rejects a resilience and synthesis pair that is not one analysis, `exposure.py resolve` rejects a synthesis whose ref is not its run dir's scan, and the flagged prose is fixed.

**Architecture:** No new module, contract or script. `resilience_evidence.py` records the SHA-256 of the synthesis file's bytes in `inputs.synthesis_sha256` (a new optional schema property); `resilience_check.py` and `resilience_report.py` recompute it, because the checker compares `inputs` to a rebuilt worklist; `chaos_plan.py` requires and compares it. `exposure.py resolve` reads `<run_dir>/depscan.json` and compares refs. The rest is skill prose, each change pinned by a test.

**Tech Stack:** Python 3.11+ standard library only (`hashlib`, `json`, `pathlib`); pytest and unittest in the flat `tests/` directory; `uv run` for everything; ruff.

**Spec:** `docs/superpowers/specs/2026-12-05-synthesize-followups-design.md` (approved and frozen; executors read it with this plan).

**Base and verification:** written against `b3dd82b`, where the suite is `3699 passed, 1 skipped`. The code changes of Tasks 1 to 3 and their fixture changes were applied to a `git archive` export of `b3dd82b` outside the repository: the fail-before and pass-after results quoted in those tasks were observed there, and with all three applied the whole suite passed (`3711 passed, 1 skipped`: the 12 regression cases of Tasks 2 and 3 on top of the 3699). The other code tests of Tasks 1 and 2 were then run against the same export and pass. No prose edit or prose pin (in Tasks 1 to 3, or Tasks 4 to 6) was prototyped.

**Recon results the spec left to this plan:** no test pins the six discovery skills' shared wording today ("Emit the full envelope", "before returning it", "by another of the six discovery skills" appear in no test), so Task 4 adds the pins. There is one resilience schema and no vendored copy: `chaoslib/inputs.py` reads the fields by hand, and `tests/test_chaos_inputs.py::test_constants_match_the_published_schemas` ties its constants to `discover`'s schema. `tests/fixtures/exposure/gate_skills.json` pins no `file:line` in a file this plan edits. `depscan.json` always has a `ref` key (`depscanlib/report.py:71`), `null` or `{name, commit}` (`depscanlib/run.py:107`).

## Global Constraints

- **No version moves.** No `version` in any `plugin.json` or `marketplace.json`, and no `contract_version`: `inputs.synthesis_sha256` is a new *optional* property, "with no version bump, so existing resilience files still validate".
- **No derived-artifact steps.** No plugin or skill is added, removed or renamed and no frontmatter changes: do not touch `scripts/verify-marketplace.sh`, the Codex manifests or `README.md`. `docs/ARCHITECTURE.md` changes in Tasks 2 and 5 only, prose and one table cell; **the Mermaid graph is unchanged (no re-render)**.
- **Anti-goal (spec):** "A guard that switches off silently. A missing input the check needs is an error, not a skip." No new parameter that a check needs may default to a value that skips the check in a CLI path.
- **The digest** is the SHA-256, lowercase hex, 64 characters, of the **raw bytes** of the synthesis file (`read_bytes()`, never re-encoded text). `discover` and `test-integration` cannot share code, so each computes it the same way on its own.
- **Refs are equal** "when both are null (working tree) or both carry the same `commit`". A synthesis omits `ref` for a working-tree run; `depscan.json` writes `"ref": null`.
- Discovery skills stay read-only toward the target: every write goes to the run dir.
- **Cite by content, not line number.** Line numbers are from `b3dd82b`. If the text has moved, make the same change under the named heading or step. If you cannot find the text, stop and report.
- **Wrap widths are tested:** 120 columns in `chaos-plan/SKILL.md`, 92 in `integration-test-plan/SKILL.md` (`tests/test_report_skills.py::test_skill_prose_lines_fit_their_wrap_width`). Prose tests compare on collapsed whitespace, so wrap new prose to fit its neighbors.
- `ruff format --check .` also formats ` ```python ` blocks in Markdown (line length 120), this plan's included: a Python block added to any `.md` file must be format-clean.
- The profile skills (`stack`, `topology`) must not name `synthesize`, `dependency-model` or any of the six discovery skills (`tests/test_dependency_model_coupling.py::test_profile_skills_are_not_modified_to_know_about_this_plugin`).
- `uv run` everything; `rg` with an explicit path; American English. Stage only the files a task names; never `git add -A`; no pull request, merge or push. End each commit message with the attribution lines your dispatch gives you.
- A task that cannot be completed as written stops and reports. It does not weaken a test or edit a file the task does not name (a test that fails only because a fixture lacks the new digest or `depscan.json` is fixed in that fixture, and reported).
- Run the tasks in order, one at a time in one working tree (Task 2 needs Task 1's example; Task 5 describes Task 4's behavior).

### Done gate (run all five after each task; show the result)

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run scripts/gen_codex_manifests.py --check
bash scripts/verify-marketplace.sh
```

## Review Focus

Input classes the spec implies and no spec item names a test for. Each has its test in the owning task.

1. **A digest that was copied by hand and mangled.** `resilience` step 8 has the agent copy `inputs` from the worklist. A wrong, truncated, upper-case or non-string `synthesis_sha256` must be caught by `resilience_check.py` (exit 1 naming the field) and by `chaos_plan.py` (exit 2 naming the field), never compared loosely. Tasks 1 and 2.
2. **A byte-identical copy of the synthesis file at another path** (`cp` into a work dir) is the same analysis and must be accepted; a re-serialized copy has other bytes and is refused. Task 2.
3. **A `depscan.json` that is unreadable or not an index** (`{`, `[]`, `{}`, `"ref": "main"`) must exit 2 naming the file, never be read as "working tree". Task 3.
4. **The same commit under another ref name** (`main` and `HEAD`) is the same ref and must be accepted. Task 3.
5. **A `resilience.json` from before this change** has no digest: the run report still renders it (schema-optional; `tests/fixtures/run_report/full/resilience.json` has none and its tests are untouched), `chaos_plan.py` refuses it naming the remedy (Task 2), and `resilience_check.py` and the checked `resilience_report.py` refuse it (Task 1; spec gap 1).

## Spec gaps (listed, not resolved: each needs Eric's confirmation before its task is dispatched)

The tasks are written for option A of each, so the plan is executable as it stands; option B is the edit to make if Eric chooses it.

**Resolved 2026-12-05:** gap 1 option A (Eric: the checker recomputes and compares the digest). Gap 2 option A (controller call: name the absent file and invoke that skill again). Gap 3 option B (controller call: the list names every file in the run dir; the edit is in Task 5).

1. **What the resilience checker does with the digest (Task 1).** The spec names only `resilience_evidence.py`, but `resiliencelib/check.py:252` requires `contract["inputs"] == worklist["inputs"]` against a worklist that `resilience_check.py` and the checked `resilience_report.py` rebuild, so a digest added by the evidence script alone fails every new file's own step-8 check. **A (written):** both scripts recompute the digest and compare it. Consequence the spec does not state: a `resilience.json` from before this change, or one checked against another synthesis file, now fails those two scripts (exit 1 and exit 2) with a message naming `inputs.synthesis_sha256`. **B:** the checker ignores the key. Old files keep passing, and a digest the agent mis-copied in step 8 is found only by `chaos-plan`. For B: `_coverage` drops the key from both sides and adds no error, the two scripts pass no digest, the three Task 1 tests that expect exit 1 or 2 for a wrong digest go, and Step 4 is not needed.
2. **What `synthesize` does when a skill replied but its file is absent (Task 5).** The spec forbids writing the file from the reply and is silent on the remedy. **A (written):** step 1 says to name the missing file and invoke that skill again. **B:** say nothing; drop that sentence and its needle.
3. **The `running-discovery.md` "holds only" list stays incomplete after item 4 (Task 5).** The spec adds `synthesis.json`, `exposure.json`, `resilience.json` and the six envelopes. The run dir also holds `exposure.resolution.json`, `graphify-out/`, `graph.calls.json`, `journeys.json`, `synthesis.exposure.json`, `refused.json` and a `--ref` run's `dependencies.md`, among others. **A (written):** the spec's list, literally. **B:** name those too, or drop "only".
4. **Wording nits in the spec, followed by content, no decision needed:** "step 13" is the last step's number in `service` and `config` only (8, 12, 10, 10 elsewhere); item 11's "the way `journeys` does" matches no text in `journeys/SKILL.md` (the "file-writing tool, as exact JSON" wording is in `exposure/SKILL.md` step 2, which Task 5 mirrors); Decision 2's "the `--synthesis` file" is a positional `SYNTHESIS.json` argument of `resilience_evidence.py`.

## Decisions this plan makes (flag to the reviewer; none changes a spec decision)

- **The published resilience example carries the real digest of `synthesis.example.json` (Task 1).** Several chaos tests pass the two example files to `chaos_plan.py` directly, so the pair must match. A test pins the equality and says how to refresh it; editing `synthesis.example.json` now means updating that one value.
- **`before returning it` is fixed in all seven skills (Tasks 4 and 5).** Item 1 names `synthesize`; the six discovery skills carry the same sentence and now also reply with a path.
- **`package`'s syft-missing stop saves its failed envelope (Task 4)**, and the six skills' "handed a run dir by another of the six discovery skills" loses its qualifier, since `synthesize` is now the one handing it.
- **Other stale instances fixed with the item they belong to:** `exposure/SKILL.md` step 2 "the directory `synthesize` saves its envelopes and its contract in" (Task 3) and `running-discovery.md` sequence steps 2 and 4 (Task 5).
- **`dependency-model/SKILL.md` joins the wrap-width test at 92 (Task 6)**, so item 8's wrap has a test that fails before it.

## Spec item mapping

| # | Item | Task |
|---|---|---|
| 1 | `synthesize`: "before returning it" | 5 |
| 2, 10 | `synthesize` Output location: moved-ref guard, `--ref` rerun | 5 |
| 3 | Decision 1: six skills save; topology hands on; synthesize takes paths | 4 (producers), 5 (`synthesize`) |
| 4 | `running-discovery.md` run dir list | 5 |
| 5 | `ARCHITECTURE.md` Contract row | 5 |
| 6 | Decision 2: chaos-plan pairs by digest | 1 (producer), 2 (consumer) |
| 7 | Decision 3: exposure requires the run dir's scan | 3 |
| 8 | `dependency-model` wrap; `dependency-report` pin | 6 |
| 9 | `integration-test-plan` absent-file clauses | 6 |
| 11 | `synthesize` step 6: how to write the file | 5 |

---

### Task 1: `resilience` records the digest of the synthesis file it analyzed

**Files:**
- Modify: `discover/scripts/resiliencelib/evidence.py` (`build_worklist` :247, `inputs` :290), `discover/scripts/resiliencelib/check.py` (`_coverage` :251, `check_documents` :341), `discover/scripts/resilience_evidence.py` (:53-59), `discover/scripts/resilience_check.py` (:56-62), `discover/scripts/resilience_report.py` (:64-72)
- Modify: `discover/references/contracts/resilience.schema.json` (`inputs.properties`), `discover/references/contracts/examples/resilience.example.json`, `discover/skills/resilience/SKILL.md` (step 8)
- Test: `tests/resilience_fixtures.py`, `tests/test_resilience_evidence.py`, `tests/test_resilience_check.py`, `tests/test_resilience_report.py`, `tests/test_resilience_skill.py`, `tests/test_resilience_contract.py`

**Interfaces (produces):**
- `resiliencelib.evidence.read_json_with_sha256(path) -> tuple[object, str]`: one `read_bytes()`; the document from `json.loads(data.decode("utf-8"))` and `hashlib.sha256(data).hexdigest()`; raises `OSError` or `ValueError` as each script's `_load` does.
- `build_worklist(synthesis, scan, modes, exposure=None, *, synthesis_sha256: str | None = None) -> dict`: given a digest, `inputs["synthesis_sha256"]` is that string; given `None`, the key is absent (a library caller that holds no file).
- `check_documents(contract, synthesis, scan, modes, exposure=None, *, synthesis_sha256: str | None = None) -> list[str]`, passed through to `build_worklist`. The three scripts always pass a digest.
- Contract: `inputs.synthesis_sha256`, optional, `{"type": "string", "description": "SHA-256, lowercase hex, of the bytes of the synthesis file that was analyzed. A content hash of that file, not a commit hash."}`. No `pattern`: the repository's validators do not implement it.
- Checker error, added when the two digests differ (either may be absent): `$: coverage: inputs.synthesis_sha256 <contract's, repr> is not the SHA-256 of the synthesis file checked against (<worklist's, repr>); copy inputs from the worklist built from that file`. The rest of `inputs` is compared without that key and keeps `$: coverage: inputs differ from the worklist's`.
- Tests: `resilience_fixtures.contract(root, synthesis_file=None) -> dict`: the example for the fixture with `inputs.synthesis_sha256` set to the SHA-256 of `synthesis_file`'s bytes, or **removed** when no file is given (in-process tests build the worklist without one).

- [ ] **Step 1: Write the failing tests**

  | Test | Arrange | Assert |
  |---|---|---|
  | `test_resilience_evidence.py::TestWorklist::test_inputs_carry_the_synthesis_digest_only_when_given` | `self.worklist()`; `build_worklist(self.synth, self.scan, MODES, synthesis_sha256="ab" * 32)` | key absent in the first; `"ab" * 32` in the second |
  | `test_resilience_evidence.py::TestCli::test_cli_records_the_sha256_of_the_synthesis_file_bytes` | synthesis written as `json.dumps(self.synth, indent=3).encode() + b"\r\n"`; `run_cli(synth_path=sp)` twice | exit 0; `inputs.synthesis_sha256 == hashlib.sha256(sp.read_bytes()).hexdigest()`; both stdouts equal |
  | `test_resilience_check.py::TestCli::test_a_digest_that_is_not_the_synthesis_files_exits_1_naming_the_field` | contract digest set to `"0" * 64`, to its own value upper-cased, and deleted (a file from before this change); `run_cli(contract)` | each: exit 1 and `$: coverage: inputs.synthesis_sha256` in stdout |
  | `test_resilience_check.py`, a `Base` subclass, `test_a_recorded_digest_is_an_error_when_the_checker_was_given_none` | `self.w.contract["inputs"]["synthesis_sha256"] = "0" * 64` (the in-process worklist has none) | `self.assert_rule(self.w.check(), "coverage", "inputs.synthesis_sha256")` |
  | `test_resilience_report.py::test_checked_run_refuses_a_synthesis_other_than_the_one_analyzed` | rewrite `world[0]` as `json.dumps(json.loads(text))` (same document, other bytes) | `cli.main(_args(world, "--out", ...)) == 2`; `inputs.synthesis_sha256` in the error |
  | `test_resilience_contract.py::TestResilienceSchema::test_example_digest_is_the_synthesis_examples` | `hashlib.sha256((CONTRACTS / "examples" / "synthesis.example.json").read_bytes())` | equals `_example()["inputs"]["synthesis_sha256"]`; failure message "synthesis.example.json changed: set this value" |
  | `test_resilience_contract.py::TestResilienceSchema::test_synthesis_sha256_is_an_optional_string` | `SCHEMA["properties"]["inputs"]` | property `type` is `"string"`; not in `required` |
  | `test_resilience_skill.py`, beside the other step pins | flattened `SKILL` text | contains "`inputs.synthesis_sha256` is the SHA-256 of the `<synthesis>` file's bytes" |

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest -q tests/test_resilience_evidence.py tests/test_resilience_check.py tests/test_resilience_report.py tests/test_resilience_contract.py tests/test_resilience_skill.py`
Expected: the new tests FAIL (`unexpected keyword argument 'synthesis_sha256'`, `KeyError: 'synthesis_sha256'`, exit 0 where 1 or 2 is expected); every existing test passes.

- [ ] **Step 3: Implement the interfaces above**

  - `resilience_evidence.py` and `resilience_check.py` read the `synthesis` label with `read_json_with_sha256` inside the existing load loop (its `except (OSError, ValueError)` covers it) and pass `synthesis_sha256=`. `resilience_report.py` does the same on its checked path, hashing the bytes it parses.
  - Schema: add the property after `synthesis_contract_version`; `required` is unchanged. Example: add `"synthesis_sha256"` with the output of `shasum -a 256 discover/references/contracts/examples/synthesis.example.json` (`3463c26cc9de785dc8ea0d3903cb1ee2f1acdb820d840b53928ab242454ba760` at `b3dd82b`).
  - `resilience/SKILL.md` step 8, after "the checker rejects any other value).": "`inputs.synthesis_sha256` is the SHA-256 of the `<synthesis>` file's bytes: pass that same file to the checker, and never edit the value or the file."

- [ ] **Step 4: Update the fixtures the digest reaches**

  `resilience_fixtures.contract` as in Interfaces. Three call sites write a real synthesis file and run a script, so they pass that file (observed: exactly these three fail otherwise): `tests/test_resilience_check.py::TestCli.setUp` (write `self.tmp / "synthesis.json"` as `run_cli` does, then `fixtures.contract(self.root, that_path)`), the `world` fixture in `tests/test_resilience_report.py` (write the synthesis first, then build the contract from its path), and `tests/test_resilience_skill.py::TestPipeline::test_cli_scripts_in_skill_order` (`fixtures.contract(root, synthesis)`).

- [ ] **Step 5: Run the tests, then the done gate**

Run: `uv run pytest -q tests/test_resilience_evidence.py tests/test_resilience_check.py tests/test_resilience_report.py tests/test_resilience_contract.py tests/test_resilience_skill.py tests/test_chaos_cli.py tests/test_run_report_whole.py`
Expected: PASS. Then the five done-gate commands. Second run: the worklist stays byte-identical for the same input bytes (the CLI test above pins it).

- [ ] **Step 6: Commit** `fix(discover): resilience records the SHA-256 of the synthesis file it analyzed, and its checker verifies it (#154)`

### Task 2: `chaos-plan` rejects a resilience and synthesis pair that is not one analysis

**Bug:** `chaos_plan.py generate` accepts any synthesis with the same `target` and `ref`; on a working-tree run both refs are null, so a wrong `--synthesis` passes.

**Files:**
- Modify: `test-integration/scripts/chaoslib/cli.py` (`read_json_object` :42), `test-integration/scripts/chaoslib/inputs.py` (`read_resilience` :244, `require_same_analysis` :420), `test-integration/scripts/chaos_plan.py` (`_generate` :96-100)
- Modify: `test-integration/skills/chaos-plan/SKILL.md` (step 2), `docs/ARCHITECTURE.md` (the paragraph beginning "`test-integration:chaos-plan` also spans plugins")
- Test: `tests/test_chaos_cli.py`, `tests/test_chaos_inputs.py`, `tests/test_chaos_plumbing.py`, `tests/test_chaos_skill.py`

**Interfaces:**
- Consumes: `inputs.synthesis_sha256` in `resilience.json` and in the published example (Task 1).
- Produces: `chaoslib.cli.read_json_object_with_sha256(path: Path, label: str) -> tuple[dict, str]`: today's `read_json_object` body, reading `read_bytes()` once and decoding as UTF-8, returning the object and the SHA-256 of those bytes. `read_json_object` returns its first element. Same errors, same FIFO guard.
- Produces: `read_resilience(doc)`'s result gains `"synthesis_sha256": str`. It raises `resilience: $.inputs.synthesis_sha256: missing: this file does not record which synthesis file it analyzed; re-run discover:resilience` when the key is absent or null, and `resilience: $.inputs.synthesis_sha256: expected 64 lowercase hex characters, got <_show(value)>` for anything that is not `[0-9a-f]{64}`.
- Produces: `require_same_analysis(resilience, synthesis, exposure, *, synthesis_sha256: str, resilience_file: Path, synthesis_file: Path) -> None`. The keyword arguments are required. Target and ref are checked first, as today; then `inputs: synthesis differs: <resilience_file> was built from a synthesis file whose SHA-256 is <recorded>, but <synthesis_file> has <actual>; pass the synthesis.json that discover:resilience analyzed, or re-run discover:resilience on this one`.

- [ ] **Step 1: Write the failing regression tests** (`tests/test_chaos_cli.py`)

```python
def test_a_synthesis_other_than_the_one_resilience_analyzed_is_refused(tmp_path):
    """#154: same target, both working-tree, but not the file resilience read."""
    paths = inputs(tmp_path)
    doc = json.loads(paths["synthesis"].read_text(encoding="utf-8"))
    doc["inventory"]["categories"]["service"]["dependencies"].pop()
    paths["synthesis"].write_text(json.dumps(doc), encoding="utf-8")
    message = assert_json_error(generate(paths, outdir(tmp_path) / "plan.json"))
    assert "synthesis differs" in message
    assert str(paths["resilience"]) in message and str(paths["synthesis"]) in message
    assert list(outdir(tmp_path).iterdir()) == []
```

  - `test_a_resilience_file_without_the_synthesis_digest_is_refused`: pop `inputs.synthesis_sha256` from the resilience copy; the error has `$.inputs.synthesis_sha256` and `re-run discover:resilience`.
  - `test_a_byte_identical_copy_of_the_synthesis_is_accepted_and_a_reserialized_one_is_not`: `shutil.copyfile` the synthesis into another directory and pass the copy: exit 0. Rewrite the copy as `json.dumps(doc, indent=2)`: `assert_json_error`.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest -q tests/test_chaos_cli.py -k "other_than_the_one or without_the_synthesis_digest or byte_identical"`
Expected (observed at `b3dd82b` for the first two): FAIL with `assert 0 == 2`: a plan is generated from the mismatched pair.

- [ ] **Step 3: Write the unit tests**

  - `tests/test_chaos_inputs.py`, a helper `_same(res, syn, exp, digest=None)` calling `require_same_analysis` with `synthesis_sha256=res["synthesis_sha256"] if digest is None else digest`, `resilience_file=Path("/work/resilience.json")`, `synthesis_file=Path("/work/synthesis.json")`.
  - `test_digest_mismatch_names_both_files_and_both_digests`: `_same(res, syn, None, digest="f" * 64)` raises `ChaosError` whose text has `inputs: synthesis differs`, both paths, `res["synthesis_sha256"]` and `"f" * 64`; with `dict(syn, target="/other/repo")` and the same wrong digest it raises `target differs` (target and ref are diagnosed first).
  - `test_resilience_digest_must_be_64_lowercase_hex`, parametrized over `7, "", "a" * 63, "A" * 64, "g" * 64, ["a" * 64]`: `read_resilience` raises matching `^resilience: \$\.inputs\.synthesis_sha256: expected 64 lowercase hex`.
  - `test_resilience_without_inputs_or_digest_is_refused`: with `inputs` popped, `inputs.synthesis_sha256` popped, and `inputs` set to `[]`, `read_resilience` raises matching `^resilience: \$(\.inputs(\.synthesis_sha256)?)?: `.
  - `test_reads_the_published_resilience_example` also asserts `result["synthesis_sha256"] == resilience_doc()["inputs"]["synthesis_sha256"]`.
  - `tests/test_chaos_plumbing.py::test_read_json_object_with_sha256_hashes_the_bytes_it_parsed`: a file holding `b'{"a": 1}\r\n'` reads as `({"a": 1}, hashlib.sha256(b'{"a": 1}\r\n').hexdigest())`.

- [ ] **Step 4: Implement the interfaces above.** `_generate` reads the synthesis with `read_json_object_with_sha256` and passes the digest, `inputs["resilience"]` and `inputs["synthesis"]` to `require_same_analysis`.

- [ ] **Step 5: Update the existing callers and fixtures**

  - The three existing tests in `tests/test_chaos_inputs.py` that call `require_same_analysis` (`test_same_analysis_accepts_the_examples_and_rejects_mismatches`, `test_target_mismatch_names_both_long_targets_in_full`, `test_ref_mismatch_names_both_64_char_commits_in_full`) call `_same` instead; their assertions are unchanged.
  - `tests/test_chaos_cli.py::inputs()` re-serializes the examples, so it writes the synthesis first and sets the resilience copy's `inputs.synthesis_sha256` to the SHA-256 of the synthesis file it wrote (observed: without this, 19 tests in the file fail). Tests that pass the two published example files directly need no change (Task 1's example digest).

- [ ] **Step 6: Prose and its pins**

  - `chaos-plan/SKILL.md` step 2, after "A missing synthesis file is looked for as `synthesis.json` beside the resilience file.": "The pair is checked by digest, not by location: `resilience.json` records the SHA-256 of the synthesis file it analyzed (`inputs.synthesis_sha256`), and step 5's `generate` exits 2 when the synthesis file is not that file, the one found beside the resilience file included, or when the resilience file records no digest. Then use the synthesis file `discover:resilience` analyzed, or invoke `discover:resilience` again with `--synthesis <synthesis.json>`; never edit the digest." Wrap at 120.
  - `docs/ARCHITECTURE.md`, in the "also spans plugins" paragraph, before "It executes nothing.": "`resilience.json` records the SHA-256 of the synthesis file it analyzed (`inputs.synthesis_sha256`), and `chaos-plan` refuses a pair whose synthesis file is not that file."
  - `tests/test_chaos_skill.py::test_step_two_says_the_pair_is_checked_by_digest`: the step 2 slice (as `test_step_two_takes_the_synthesis_path_that_synthesize_reports` cuts it) has "The pair is checked by digest, not by location", "`inputs.synthesis_sha256`" and "never edit the digest"; `squash(ARCHITECTURE.read_text(encoding="utf-8"))` has "`chaos-plan` refuses a pair whose synthesis file is not that file".

- [ ] **Step 7: Run the tests, then the done gate**

Run: `uv run pytest -q tests/test_chaos_cli.py tests/test_chaos_inputs.py tests/test_chaos_plumbing.py tests/test_chaos_skill.py tests/test_report_skills.py tests/test_report_hooks.py`
Expected: PASS (observed for the code, fixtures and the tests above). Report the Step 2 failure and this pass together.

- [ ] **Step 8: Commit** `fix(test-integration): chaos-plan refuses a synthesis that is not the file resilience analyzed (#154)`

### Task 3: `exposure.py resolve` requires the run dir's scan and its ref

**Bug:** `resolve` never compares the synthesis's `ref` with the scan in the run dir it is given, so a synthesis handed for another ref is resolved against the wrong tree.

**Files:**
- Modify: `discover/scripts/exposure.py` (`resolve` :137-150, module docstring :8-15), `discover/skills/exposure/SKILL.md` (step 2)
- Test: `tests/exposure_fixture.py`, `tests/test_exposure_resolve.py`, `tests/test_exposure_link.py`, `tests/test_exposure_enrich.py`, `tests/test_exposure_coupling.py`

**Interfaces (produces):**
- `exposure._require_scan_ref(run_dir: Path, synthesis: dict, synthesis_path: Path) -> None`, raising `ExposureError` (exit 2 through `main`). `resolve` calls it directly after `_check_dirs(...)` and before the `out.exists()` check, so the existing "is not a directory" and "inside the scan root" errors keep their precedence and a refusal writes nothing. Messages:
  - no file: `--run-dir <run_dir> holds no depscan.json; pass the run dir that depscan.py --write printed for this path and ref`
  - not an index: `<run_dir>/depscan.json: expected a depscan.py index with a 'ref' key`, or `<run_dir>/depscan.json: 'ref' must be null or an object with string 'name' and 'commit'` (unparseable JSON already raises `read_json`'s error, which names the path)
  - mismatch: `<synthesis_path> is for <ref>, but the scan in <run_dir>/depscan.json is for <ref>; re-run discover:synthesize on the current ref`, each `<ref>` rendered as `the working tree` or `<name> at commit <commit>`.
- Tests: `exposure_fixture.write_scan(run_dir, ref=None) -> Path`: creates `run_dir` (parents, `exist_ok`) holding `depscan.json` with `{"ref": ref}`, and returns it.

- [ ] **Step 1: Add `write_scan` and write the failing regression tests** (`tests/test_exposure_resolve.py`)

```python
MAIN = {"name": "main", "commit": "a" * 40}


def _synthesis_at(inputs, ref):
    doc = fixture_synthesis()
    if ref is not None:
        doc["ref"] = ref
    inputs[0].write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize(
    "scan_ref,synthesis_ref,names",
    [
        (None, MAIN, ["the working tree", "a" * 40]),
        (MAIN, None, ["the working tree", "a" * 40]),
        (MAIN, {"name": "main", "commit": "b" * 40}, ["a" * 40, "b" * 40]),
    ],
)
def test_synthesis_for_another_ref_than_the_scan_is_refused(
    scan_ref, synthesis_ref, names, repo, inputs, tmp_path, capsys
):
    run_dir = write_scan(tmp_path / "run", scan_ref)
    _synthesis_at(inputs, synthesis_ref)
    assert cli(args_for(repo, inputs, run_dir)) == 2
    error = json.loads(capsys.readouterr().err)["error"]
    assert all(name in error for name in names), error
    assert "re-run discover:synthesize on the current ref" in error
    assert sorted(p.name for p in run_dir.iterdir()) == ["depscan.json"]
```

  - `test_same_commit_under_another_ref_name_is_accepted`: scan at `MAIN`, synthesis at `{"name": "HEAD", "commit": "a" * 40}`: exit 0.
  - `test_run_dir_without_a_scan_is_refused`: for a run dir that does not exist and an empty one: exit 2, the error names the run dir and `depscan.json`; afterwards the first still does not exist and the second is still empty.
  - `test_unusable_scan_is_refused_and_never_read_as_the_working_tree`, parametrized over the file texts `{`, `[]`, `{}`, `{"ref": "main"}`, `{"ref": {"name": "main"}}`: it builds its own run dir with `write_scan(tmp_path / "run")` (not the `run_dir` fixture, which Step 4 changes) and overwrites `depscan.json` with the text: exit 2, the error names `<run_dir>/depscan.json`, and no `exposure.resolution.json` is written.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest -q tests/test_exposure_resolve.py -k "another_ref or without_a_scan or unusable_scan"`
Expected (observed at `b3dd82b` with only `write_scan` added): `9 failed, 1 passed`, every failure `assert 0 == 2` (the resolve succeeds). The pass is `test_same_commit_under_another_ref_name_is_accepted`, a guard against over-rejecting.

- [ ] **Step 3: Implement `_require_scan_ref` and call it.** Remove the `run_dir.mkdir(parents=True, exist_ok=True)` that the check makes dead, and add one sentence to the module docstring's `resolve` paragraph: it exits 2 unless `RUN_DIR/depscan.json` exists and is for the synthesis's ref.

- [ ] **Step 4: Give every `resolve` fixture a scan** (observed: all four files fail without it)

  `run_dir` in `tests/test_exposure_resolve.py` returns `write_scan(tmp_path / "run")`, and the two symlink tests there drop their own `run_dir.mkdir()`; `run = write_scan(tmp_path / "run")` in the `run_dir` fixtures of `tests/test_exposure_link.py` and `tests/test_exposure_enrich.py`; `write_scan(work / "relrun")` before the `resolve` in `test_resolve_with_a_relative_run_dir_then_link_works`; `run_dir = write_scan(tmp_path / "run")` in the `work` fixture of `tests/test_exposure_coupling.py`.

- [ ] **Step 5: Prose and its pins** (`discover/skills/exposure/SKILL.md` step 2)

  - "Find the run dir, the directory `synthesize` saves its envelopes and its contract in" becomes "Find the run dir, the directory the six discovery envelopes and the `synthesis` contract are saved in".
  - After "as exact JSON.": "Step 4 exits 2 when `<run_dir>/depscan.json` is missing or its `ref` is not the contract's (both the working tree, or the same commit), so a contract handed for another ref is refused: re-run `discover:synthesize` on the current ref."
  - `tests/test_exposure_coupling.py::test_skill_reads_the_synthesis_that_synthesize_saved` gains the phrases "exits 2 when `<run_dir>/depscan.json` is missing or its `ref` is not the contract's" and "re-run `discover:synthesize` on the current ref", and asserts "`synthesize` saves its envelopes" is not in step 2.

- [ ] **Step 6: Run the tests, then the done gate**

Run: `uv run pytest -q tests/test_exposure_resolve.py tests/test_exposure_link.py tests/test_exposure_enrich.py tests/test_exposure_coupling.py`
Expected: PASS (observed for the code, fixtures and regression tests: `tests/test_exposure_*.py`, `459 passed`). Second run and leftovers: nothing is written before the check, so a refused run leaves the run dir as it was and a corrected rerun needs no cleanup.

- [ ] **Step 7: Commit** `fix(discover): exposure resolve refuses a synthesis whose ref is not its run dir's scan (#154)`

### Task 4: The six discovery skills save their own envelope; `topology` hands its run dir on to `stack`

**Files:**
- Modify: `discover/skills/{service,package,config,security,platform,network}/SKILL.md`, `discover/skills/topology/SKILL.md`
- Test: `tests/test_dependency_model_coupling.py`

**Interfaces (produces, prose Task 5 relies on):** each of the six skills saves `<run_dir>/<category>.json`, validates the saved file and replies with "that path and the summary, never the envelope text".

- [ ] **Step 1: Write the failing tests** (new class in `tests/test_dependency_model_coupling.py`)

```python
class TestDiscoverySkillsSaveTheirOwnEnvelope(unittest.TestCase):
    def test_each_skill_saves_validates_and_replies_with_the_path(self):
        for category in CATEGORIES:
            text = collapse_ws(body(skill_path(category)))
            with self.subTest(skill=category):
                self.assertLess(text.index("## Usage"), text.index("## Output location"))
                self.assertLess(text.index("## Output location"), text.index("## Procedure"))
                for needle in (
                    f"Save the envelope as `<run_dir>/{category}.json`",
                    "reply with that path and the summary, never the envelope text",
                    "This skill always has a run dir",
                    'An envelope whose `status` is `"failed"` is saved the same way',
                    "Never write into the target repo",
                    f"validate the saved file (`validate.py discovery <run_dir>/{category}.json`",
                    "Then reply with the path and a short prose summary",
                    "(exit 0 = valid) before replying.",
                    "If you were not handed a run dir, run the shared scan once",
                ):
                    self.assertIn(needle, text)
                for stale in (
                    "Emit the full envelope",
                    "before returning it",
                    "by another of the six discovery skills",
                ):
                    self.assertNotIn(stale, text)
```

  - `test_package_saves_its_failed_envelope_when_syft_is_missing`: ``'save the envelope with `status: "failed"`'`` is in `package`; ``'emit the envelope with `status: "failed"`'`` is not.
  - `test_topology_hands_a_run_dir_on_to_stack`: `topology` has "hand that run dir on to `discover:stack` when you invoke it" and "`<run_dir>/stack.json`".

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest -q tests/test_dependency_model_coupling.py -k TestDiscoverySkillsSaveTheirOwnEnvelope`
Expected: FAIL (`ValueError: substring not found` for `## Output location`; missing phrases).

- [ ] **Step 3: Edit each of the six skills** (write the skill's own name for `<category>`: `<run_dir>/service.json` in `service`)

  1. The `Validate the output with ...` line: "before returning it." becomes "before replying."
  2. "If you were not handed a run dir by another of the six discovery skills, run" becomes "If you were not handed a run dir, run".
  3. A new section between Usage and Procedure:

     ```markdown
     ## Output location

     Save the envelope as `<run_dir>/<category>.json`, in the run dir the shared scan
     printed or you were handed, and reply with that path and the summary, never the
     envelope text. This skill always has a run dir. An envelope whose `status` is
     `"failed"` is saved the same way. A second run replaces the file. Never write into
     the target repo.
     ```

  4. The last Procedure step (numbered 13, 8, 13, 12, 10 and 10 in service, package, config, security, platform and network): "Emit the full envelope, then a short prose summary" becomes "Save the envelope as Output location says and validate the saved file (`validate.py discovery <run_dir>/<category>.json`, exit 0 = valid); fix what it names and save again until it passes. Then reply with the path and a short prose summary". Keep each skill's list of counts after the colon and add "and the category's `status`"; `service` has no list today, so it gets ": service count by `details.kind`, and the category's `status`".
  5. `package` only: "emit the envelope with `status: "failed"`, an assumption saying so, and stop" becomes "save the envelope with `status: "failed"` and an assumption saying so, as Output location says (run the shared scan first if you have no run dir), reply with its path, and stop".

- [ ] **Step 4: Edit `topology/SKILL.md`** Output location: "also save it to `<run_dir>/topology.json`." becomes "also save it to `<run_dir>/topology.json`, and hand that run dir on to `discover:stack` when you invoke it, so its contract is saved as `<run_dir>/stack.json`." Name no skill other than `discover:stack`. `stack/SKILL.md` already saves when handed a run dir and is not edited.

- [ ] **Step 5: Run the tests, then the done gate**

Run: `uv run pytest -q tests/test_dependency_model_coupling.py tests/test_dependency_model_references.py tests/test_report_skills.py`
Expected: PASS, including the existing one-way guard and banned-vocabulary tests.

- [ ] **Step 6: Commit** `docs(discover): the six discovery skills save their own envelope and reply with its path; topology hands its run dir on to stack (#154)`

### Task 5: `synthesize` takes the saved paths; run dir guard; the two reference docs

**Files:**
- Modify: `discover/skills/synthesize/SKILL.md` (Validate line :18, Usage :29-43, Output location :47-52, step 1 :56-60, step 6 :182-184), `discover/references/running-discovery.md` (sequence steps 2 and 4, the run dir list :53-56), `docs/ARCHITECTURE.md` (the `| **Contract** |` row :16)
- Test: `tests/test_dependency_model_coupling.py`, `tests/test_dependency_model_references.py`

**Interfaces:** consumes Task 4's rule (each producer saves its own file and replies with the path).

- [ ] **Step 1: Write the failing tests.** Each asserts the phrases quoted in Steps 3 and 4 on collapsed whitespace:

  - `TestSynthesisIsSavedAndReadFromTheRunDir::test_synthesize_never_writes_another_skills_contract` (`synthesize`): has "(exit 0 = valid) before replying."; "handing it the run dir: it saves `<run_dir>/topology.json` and hands the run dir on to `discover:stack`, which saves `<run_dir>/stack.json`"; "handing each the run dir"; "Each saves its envelope as `<run_dir>/<category>.json` and replies with that path and a summary"; "never rewrite an envelope from a reply"; "still saves its file"; "name the missing file and invoke that skill again". Has none of "before returning it", "save their contracts to", "save its emitted envelope JSON", "take its envelope", "save it as emitted".
  - `::test_synthesize_output_location_guards_a_moved_ref`: between `## Output location` and `## Procedure`: "prints the same run dir while the ref has not moved"; "in a `--ref` run the re-run is safe: it reuses the snapshot already there"; "use the envelopes' directory as the run dir"; not "which prints the same run dir."
  - `::test_synthesize_says_how_to_write_the_file`: "Write it to `<run_dir>/synthesis.json` with the file-writing tool, as exact JSON, and validate the saved file".
  - `::test_architecture_contract_row_covers_producers_that_always_have_a_run_dir`: the line starting `| **Contract** |` has "A producer that always has a run dir (`synthesize` and the six discovery skills) always saves" and "any other producer does so when handed a run dir".
  - `tests/test_dependency_model_references.py::TestRunningDiscovery::test_run_dir_list_names_every_saved_contract_and_who_saves_it`: from "`<run_dir>` itself holds only" to "## Filtering findings by path class": "`<category>.json`", "each saved by its own skill", "`synthesis.json`", "`exposure.json`", "`resilience.json`", "`stack.json`"; the whole file no longer has "and save its contract to".

  The existing `test_synthesize_has_an_output_location_clause` must keep passing: its five needles stay in the text.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest -q tests/test_dependency_model_coupling.py tests/test_dependency_model_references.py -k "never_writes_another or guards_a_moved_ref or how_to_write or contract_row or run_dir_list"`
Expected: FAIL on the missing phrases.

- [ ] **Step 3: Edit `synthesize/SKILL.md`**

  1. Validate line: "before returning it." becomes "before replying." (item 1).
  2. Usage, standalone paragraph: after the scan, "invoke `discover:topology` (which invokes `discover:stack`) on `scan_root` — with `--ref` that is the snapshot, not the live tree — handing it the run dir: it saves `<run_dir>/topology.json` and hands the run dir on to `discover:stack`, which saves `<run_dir>/stack.json`. Never write either file yourself." The `idmap.py` command is unchanged. Then: "invoke the six discovery skills **by name** [the list, unchanged], handing each the run dir, in any order. Each saves its envelope as `<run_dir>/<category>.json` and replies with that path and a summary: use the saved file as it is, and never rewrite an envelope from a reply. Never run the inventory script by path, and never reach into a discovery skill's internals."
  3. Output location (items 2 and 10), replacing "run `depscan.py` with `--write` again on the same path and `--ref`, which prints the same run dir.": "run `depscan.py` with `--write` again on the same path and `--ref`. It prints the same run dir while the ref has not moved (the run dir is keyed on the commit), and in a `--ref` run the re-run is safe: it reuses the snapshot already there. If it prints another directory than the one the envelopes are in, the ref moved between the two scans: use the envelopes' directory as the run dir."
  4. Step 1: "Gather the six envelopes. For each discovery skill whose output you were not already handed, invoke it by name, handing it the run dir and passing the same `--ref` to each; it saves `<run_dir>/<category>.json` and replies with the path. A skill that reports `status: "failed"` for its category still saves its file: use it as saved, do not skip it or retry the scan. If a skill has replied and its file is absent, name the missing file and invoke that skill again: never write an envelope from a reply." Step 2's reconcile (rewriting ids in the saved envelopes) is unchanged.
  5. Step 6 (item 11): "Save it as `<run_dir>/synthesis.json` and validate the saved file" becomes "Write it to `<run_dir>/synthesis.json` with the file-writing tool, as exact JSON, and validate the saved file".

- [ ] **Step 4: Edit the two reference docs**

  - `running-discovery.md` run dir list (item 4): "`<run_dir>` itself holds only the contracts and shared inputs: `depscan.json`, `topology.json` and `ids.json` (steps 2 and 3), `stack.json` (on the `synthesize` path), the six envelopes `<category>.json` (each saved by its own skill), `synthesis.json` (saved by `synthesize`), `exposure.json` and `resilience.json` (saved by `discover:exposure` and `discover:resilience` when they run), `syft.json` (written by `package`, read-only for everyone else), `snapshot/` and `refused.json` (a `--ref` run), and the files `discover:exposure` writes (`exposure.resolution.json`, `graph.calls.json`, `graphify-out/`, `journeys.json`, `synthesis.exposure.json`) and `dependencies.md` (`dependency-report` on a `--ref` run)." The pinning test also asserts "`exposure.resolution.json`" and "`refused.json`". Sequence step 2: "and save its contract to `<run_dir>/topology.json`" becomes ", handing it the run dir: it saves its contract as `<run_dir>/topology.json`". Step 4: "emitting its own envelope" becomes "saving its own envelope as `<run_dir>/<category>.json`".
  - `ARCHITECTURE.md` Contract row (item 5), the Mechanism cell: "A versioned JSON schema under `<plugin>/references/contracts/`. The producing skill emits exactly one conforming JSON object. A producer that always has a run dir (`synthesize` and the six discovery skills) always saves the object as a file there and replies with the path and a summary; any other producer does so when handed a run dir, and otherwise returns the contract in its reply (small contracts may also be returned inline). The consumer is handed the contract or its path, or invokes the producer itself when running standalone."

- [ ] **Step 5: Run the tests, then the done gate**

Run: `uv run pytest -q tests/test_dependency_model_coupling.py tests/test_dependency_model_references.py tests/test_exposure_coupling.py tests/test_chaos_skill.py`
Expected: PASS.

- [ ] **Step 6: Commit** `docs(discover): synthesize takes each saved contract's path and never rewrites a reply; moved-ref guard; run dir list and Contract row (#154)`

### Task 6: `dependency-model` wrap, `dependency-report` pin, `integration-test-plan` absent-file clauses

**Files:**
- Modify: `discover/skills/dependency-model/SKILL.md` (:17), `test-integration/skills/integration-test-plan/SKILL.md` (the last paragraph of Phase 3 :94-96; Phase 6 step 9 :257-265)
- Test: `tests/test_report_skills.py`, `tests/test_dependency_model_coupling.py`, `tests/test_itest_coupling.py`

- [ ] **Step 1: Write the tests**

  - `tests/test_report_skills.py`: add `("discover/skills/dependency-model/SKILL.md", 92)` to `WRAPPED`.
  - `tests/test_dependency_model_coupling.py::TestSynthesisIsSavedAndReadFromTheRunDir::test_dependency_report_takes_a_handed_synthesis_path`: `dependency-report` has "if you were not handed a `synthesis` contract or the path of a saved `synthesis.json`" and "Take the `synthesis` contract or `synthesis.json` path you were handed".
  - `tests/test_itest_coupling.py::test_phase5_and_the_run_report_name_a_missing_saved_file_and_rerun_its_phase`: the Phase 3 slice (to `## Phase 4`) has "If `personas.json` or `journeys.json` is absent, name the missing file and re-run the journeys discovery, handed the run dir, before going on: never rebuild a contract from a subagent's summary"; the slice from "9. **Run report.**" to "## Rules" has "If `stack.json`, `docs.json` or `topology.json` is absent, name the missing file and re-run its phase (Phase 1, 2 or 3), handed the run dir, before invoking the report: never rebuild a contract from a summary".

- [ ] **Step 2: Run them**

Run: `uv run pytest -q tests/test_report_skills.py tests/test_dependency_model_coupling.py tests/test_itest_coupling.py -k "wrap_width or handed_synthesis_path or missing_saved_file"`
Expected: the wrap test FAILS for `dependency-model` (`SKILL.md:17 (102)`) and the itest test FAILS. `test_dependency_report_takes_a_handed_synthesis_path` PASSES already: it pins wording #148 wrote, and `dependency-report/SKILL.md` is not edited.

- [ ] **Step 3: Edit**

  - `dependency-model/SKILL.md` step 1: re-wrap the 102-column line ("them, saves the `synthesis` contract as `synthesis.json` in its run dir and replies with that path.") at the width of its neighbors; change no word.
  - `integration-test-plan/SKILL.md`: at the end of the Phase 3 paragraph that ends "from the run dir with the file tools, in the main session.", add the first pinned sentence. In step 9, after "with the journeys schema path when held.", add the second. Wrap both at 92.

- [ ] **Step 4: Run the tests, then the done gate**

Run: `uv run pytest -q tests/test_report_skills.py tests/test_dependency_model_coupling.py tests/test_itest_coupling.py tests/test_report_hooks.py tests/test_shortcut_skills.py`
Expected: PASS.

- [ ] **Step 5: Commit** `docs(discover,test-integration): wrap dependency-model step 1; pin dependency-report's handed path; Phase 5 and the run report name a missing saved file (#154)`

### Task 7: Whole-branch done gate

- [ ] **Step 1: Stale-wording sweep.** Each command must print nothing:

```bash
rg -n "before returning it|Emit the full envelope|save its emitted envelope|by another of the six discovery skills" discover test-integration docs/ARCHITECTURE.md README.md
rg -n "synthesize. saves its envelopes" discover/skills
git diff main --stat -- '*/plugin.json' .claude-plugin/marketplace.json README.md scripts/verify-marketplace.sh
```

- [ ] **Step 2: Run the five exit-criteria commands and show each result**

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run scripts/gen_codex_manifests.py --check
bash scripts/verify-marketplace.sh
```

Expected: ruff clean; pytest with no failure and more than the `3699 passed, 1 skipped` of `b3dd82b`; the Codex manifests in sync; `verify-marketplace.sh` `FAIL: 0`.

- [ ] **Step 3: Report** the five results, the fail-before and pass-after pairs of Tasks 2 and 3, and any fixture a task changed that this plan did not name. Do not merge, push or open a pull request.

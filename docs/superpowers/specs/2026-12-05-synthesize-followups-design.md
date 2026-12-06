# Synthesize follow-ups (#154) — design

Date: 2026-12-05. Issue: #154 (plus the three #148 items logged on #151).

## Intent

Close the minor findings from the #148 whole-branch review. #148 made `synthesize` save
`synthesis.json` in its own run dir and reply with the path (ADR 0001). This change carries that
rule through to the files `synthesize` still writes from other skills' replies, fixes the prose
the review flagged, and closes two places where mismatched inputs get through without an error.

## Goals

- Every discovery contract on the `synthesize` path is saved by the skill that produced it.
  `synthesize` never rewrites another skill's reply into a file.
- `chaos-plan` rejects a resilience/synthesis pair whose synthesis is not the file resilience
  analyzed, including on working-tree runs.
- `exposure.py resolve` rejects a synthesis whose ref differs from the scan in its run dir.
- The prose findings listed under Scope are fixed.

## Non-goals

- No plugin or contract version bumps (project rule: versions move only when Eric declares a
  feature done).
- No change to how `stack` and `topology` behave standalone. Topology passing a run dir it was
  handed on to `stack` also applies under `integration-test-plan` when that skill hands one; it
  only adds a `stack.json` beside the `topology.json` it already saves there.

## Anti-goals

- A guard that switches off silently. A missing input the check needs is an error, not a skip.

## Decisions (human-made, 2026-12-05)

1. **The six discovery skills always save their own envelope.** `service`, `package`, `config`,
   `security`, `platform` and `network` each always have a run dir (they run `depscan.py` or are
   handed one). Each saves its envelope as `<run_dir>/<category>.json`, validates the saved file,
   and replies with the path and a short summary, never the envelope text. `synthesize` hands
   `topology` the run dir so `topology` saves `topology.json`, and `topology` hands that run dir
   on to `stack`, which saves `stack.json`. Both already save when handed a run dir.
   Alternatives rejected: save only when handed a run dir (two behaviors to document and test);
   defer to its own issue.
2. **Chaos-plan pairs by synthesis digest.** `resilience_evidence.py` records
   `inputs.synthesis_sha256`, the SHA-256 of the bytes of the `--synthesis` file it read. It is a
   content hash of that file, not a commit hash. It is a new optional property of `inputs` in
   `resilience.schema.json`, with no version bump, so existing resilience files still validate
   (the run report and its fixtures are unaffected). `resilience_evidence.py` puts it in the
   worklist's `inputs`, which resilience step 8 already copies into `resilience.json`.
   `chaos_plan.py` requires it: `read_resilience` rejects a resilience document without the
   digest, telling the user to re-run `discover:resilience`, and `require_same_analysis` rejects
   a pair whose digest does not match the synthesis file's bytes, naming both files. Optional
   in the schema, required by the consumer that needs it (Eric chose this over making it
   required in the schema, 2026-12-05). Alternatives rejected: prose only (a wrong `--synthesis` still passes);
   comparing mtimes (copying or touching a file breaks it).
3. **Exposure requires the run dir's scan.** `exposure.py resolve` reads `<run_dir>/depscan.json`
   and exits 2 when it is missing or when its `ref` differs from the synthesis's `ref`. Refs are
   equal when both are null (working tree) or both carry the same `commit`. The error names both
   refs and tells the agent to re-run `discover:synthesize` on the current ref. Every caller passes
   the depscan run dir (`exposure/SKILL.md:85`). Alternative rejected: compare only when the file exists (the guard switches off silently).

## Scope (the 11 items)

From #154:

1. `synthesize/SKILL.md` (~18): "before returning it" → "before replying", so it no longer
   contradicts "never the contract text".
2. `synthesize/SKILL.md` Output location (~49-52): re-running `depscan.py --write` prints the same
   run dir only while the ref has not moved (run.py keys the run dir on the commit). Add the guard
   exposure step 2 has: if the printed dir differs from the one the envelopes are in, the ref moved,
   so use the envelopes' directory. Also say a re-run in a `--ref` run is safe (`prepare` reuses the
   snapshot). This merges the #151 `--ref` rerun item.
3. Implement Decision 1:
   - `synthesize/SKILL.md` Usage and step 1 (~29-43, ~56-60): hand each skill the run dir and take
     the saved path; synthesize no longer saves envelopes, `stack.json` or `topology.json` itself.
     A skill reporting `status: "failed"` still saves its file. Step 2's reconcile still rewrites
     ids in the saved envelopes in `<run_dir>`; that is editing a saved file, not rewriting a reply,
     and stays.
   - The six discovery `SKILL.md` files: a new Output location clause (save
     `<run_dir>/<category>.json`, validate, reply with path and summary) and step 13 ("Emit the
     full envelope") reworded to match.
   - `topology/SKILL.md`: when handed a run dir, hand it on to `stack`.
   - Tests that pin the shared wording across the six skills: find them with `rg` first and update
     them in the same task.
4. `discover/references/running-discovery.md` (~53-56): the "`<run_dir>` itself holds only" list
   adds `synthesis.json`, `exposure.json`, `resilience.json`, and the six `<category>.json`
   envelopes (now named as saved by each skill).
5. `docs/ARCHITECTURE.md` (~14): the Contract row says a producer saves its contract when handed a
   run dir. Reword it to cover producers that always have a run dir (`synthesize` and the six
   discovery skills) as well as those that save only when handed one.
6. `chaos-plan`: implement Decision 2, and update `chaos-plan/SKILL.md` (~52-53) to say the
   beside-the-resilience lookup is checked by digest.
7. `exposure`: implement Decision 3, and update `exposure/SKILL.md` (~63-69) to name the new error.
8. `dependency-model/SKILL.md` (~17): wrap the 102-column line. Add a pinning test for the
   `dependency-report/SKILL.md` (~43-45) "or `synthesis.json` path you were handed" wording.

From #151:

9. `integration-test-plan/SKILL.md` (~94-96, ~259): Phase 5 (`personas.json`, `journeys.json`) and
   the Run report step (`stack.json`, `docs.json`, `topology.json`) get the "if the file is absent,
   name it and re-run its phase" clause Phase 6 has.
10. Merged into item 2.
11. `synthesize/SKILL.md` step 6 (~179-185): say how to write the file: the file-writing tool, as
    exact JSON, the way `journeys` does.

## Constraints

- Discovery skills stay read-only toward the target; every write goes to the run dir.
- Prose changes that tests pin get test updates; new behavior gets tests (a regression test that
  fails without the fix for items 6 and 7).
- Exit criteria: the five CI checks in CLAUDE.md.

## Left to the builder

- Exact summary wording each discovery skill replies with (mirror synthesize: counts and status).
- Where the digest is computed in `resilience_evidence.py` and how the error text reads, provided
  it names both files.
- Test placement, following the existing test files for each script and skill.

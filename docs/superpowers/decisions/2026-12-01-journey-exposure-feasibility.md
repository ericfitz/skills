# Journey exposure feasibility gate (#54)

Date: 2026-12-01. Plan: `docs/superpowers/plans/2026-11-30-journey-exposure.md`, Task 1.
Tools: graphify 0.9.123, sem 0.30.1. Gate harness: `tests/exposure_gate.py`; gate inputs: `tests/fixtures/exposure/`.
Reproduce: `uv run tests/exposure_gate.py fixture --out <f> --sem` and
`uv run tests/exposure_gate.py run --root . --input tests/fixtures/exposure/gate_skills.json --out <f> --sem`.

All thresholds, labels and the fixture composition are the plan's, unchanged. Every `expect_text` in
`gate_skills.json` matched the tree at the run commit (no line drifted after discover:resilience landed).
Measured on the call-only graph (`graph.calls.json`); `raw` is the plain graph.

## Fixture repository

| Measure | Threshold | Measured | Pilot | Result |
|---|---|---|---|---|
| Threshold 1: sites resolved / code sites | >= 0.90 | 4/4 = 1.00 | n/a | ok |
| Threshold 2: entries resolved / expected; wrong | >= 0.60; 0 | 5/5 = 1.00; 0 | n/a | ok |
| Threshold 3: static recall | >= 0.90 | 5/5 = 1.00 | 5/5 | ok |
| Threshold 4: false reachable | <= 0.05 | 0/13 = 0.00 | 0/13 | ok |
| Threshold 5: overall recall | >= 0.60 | 5/7 = 0.71 | 5/7 | ok |
| Raw graph: false reachable / overall recall | evidence for Design Change 1 | 5/13 / 6/7 | 5/13 / 6/7 | matches pilot |

Seconds per query: 0.109.

## This repository (run at commit a1b3103, clean tree)

| Measure | Threshold | Measured | Pilot | Result |
|---|---|---|---|---|
| Threshold 1: sites resolved / code sites | >= 0.90 | 11/11 = 1.00 | n/a | ok |
| Threshold 2: entries resolved / expected; wrong | >= 0.60; 0 | 10/10 = 1.00; 0 | n/a | ok |
| Threshold 3: static recall | >= 0.90 | 9/9 = 1.00 | 9/9 | ok |
| Threshold 4: false reachable | <= 0.05 | 0/98 = 0.00 | 0/98 | ok |
| Threshold 5: overall recall | >= 0.60 | 9/12 = 0.75 | 9/12 | ok |
| Raw graph: false reachable / overall recall | evidence for Design Change 1 | 0/98 / 9/12 | 0/98 / 9/12 | matches pilot |

Seconds per query: 0.163.

Run provenance: first run on the working tree at base f2c6c2d plus the then-uncommitted gate files; re-run after
committing, on a clean tree at a1b3103, with identical numbers (`git ls-files | wc -l` gives 423 tracked files, 181 of
them `.py` or `.sh`; the graph is built from the working tree by `graphify update`, so graph size is not separately claimed).

## sem (Step 10)

sem was run with `HOME` pointed at a throwaway directory, so nothing was written to `~/.sem`.
Disagreements between graphify's site attribution and sem's innermost function or class: fixture 0/4, this repository 0/11.
Threshold for adoption is `disagreements / sites > 0.05` on either repository. Decision: sem is not adopted.

## Pairs that differ from their label

| Repository | Journey | Dependency | Label | Call-only | Raw |
|---|---|---|---|---|---|
| fixture | J1 | stripe-api | reachable, dynamic-import | no_path | no_path |
| fixture | J1 | statsd | reachable, module-level | no_path | path (structural hint) |
| this repository | bump | github-codehost | reachable, dynamic-import | no_path | no_path |
| this repository | bump | github-tracker | reachable, dynamic-import | no_path | no_path |
| this repository | bump | go-toolchain | reachable, dynamic-import | no_path | no_path |

No false `reachable` on the call-only graph in either repository. The five fixture pairs that the raw graph reports as
`path` between unrelated symbols (same-file `contains` hops) are the evidence for Design Change 1.
No pair came back `ambiguous` or `no_node`.

## Limits of this gate

- Threshold 2 on this repository (10/10) is close to tautological. All ten code evidence anchors are `def main` lines
  (checked against `gate_skills.json`: ten lines, all `def main...`), so rule 3(a) maps the node starting at the
  line to `main` and the `entry_point` strings are never consulted. Only the fixture exercises real heuristics: J1 to J4
  (literal search), J5 (rule 3c on a `set_defaults` line) and J6 (no match).
- Threshold 1 on this repository (11/11): all 11 sites are `subprocess.` lines inside a named function, each expected
  node a function (`_run`, `execute`, `run_gh`, ...). Module-level, decorated and compose (not-code) cases appear only in
  the fixture (4 resolved sites plus one not-code site).
- The fixture is Python only. Labels are hand-made: 12 truly reachable pairs among 110 here, 7 among 20 in the fixture.
- sem was compared on 15 sites in total (0 of 4 on the fixture, 0 of 11 here), not on the 817-site planning pilot. No
  `ambiguous` or `no_node` path outcome occurred in either live run, so those branches are covered by unit tests only.

## Verdict

PASS on both repositories; sem not adopted. Task 2 may proceed once Design Changes 1 to 4 are approved.

## Addendum: wide fixture and call relations (#134, 2026-12-01)

The first gate ran one relation set, `calls`, `indirect_call`, `inherits`, `method`, `references` and `uses`
(`current`), on a fixture whose classes never had two methods called from different places. Issue #134 asked whether
that set over-reaches. A second synthetic fixture (`WIDE_FILES` in `tests/exposure_fixture.py`: Python, JavaScript and
Go; 8 journeys, 5 dependencies, 7 truly reachable of 40 pairs, all labeled from the source, none from a graph) separates
the sets, and three candidate sets were measured on three gates. Selection rule, fixed in the plan before any number
was seen (`choose` in `tests/exposure_gate.py`): a candidate must pass every threshold on all three gates; then the
fewest false `reachable` pairs, then the most truly reachable pairs reached, then the fewest relation tokens.
Graphify 0.9.123. Results: `docs/superpowers/decisions/data/2026-12-01-exposure-gate/` (nine `<gate>-<candidate>.json`
files and `summary.json`), reproduced by `uv run tests/exposure_gate.py compare --out-dir <dir> --sem`.

Candidates: `current` (the six relations above); `calls_only` (`calls`, `indirect_call`); `constructor` (`calls`,
`indirect_call`, `inherits`, `method:constructor`, a `method` link followed only into `__init__`, `__new__` or
`constructor`).

### Measurements (call-only graph; false reachable and recall as hits/denominator)

| Candidate | Gate | Sites | Entries | Static recall | False reachable | Overall recall | Result |
|---|---|---|---|---|---|---|---|
| current | base | 4/4 | 5/5 | 5/5 | 0/13 | 5/7 | pass |
| current | wide | 5/5 | 8/8 | 7/7 | 8/33 | 7/7 | FAIL (threshold 4) |
| current | repo | 11/11 | 10/10 | 9/9 | 0/98 | 9/12 | pass |
| calls_only | base | 4/4 | 5/5 | 5/5 | 0/13 | 5/7 | pass |
| calls_only | wide | 5/5 | 8/8 | 2/7 | 0/33 | 2/7 | FAIL (thresholds 3 and 5) |
| calls_only | repo | 11/11 | 10/10 | 9/9 | 0/98 | 9/12 | pass |
| constructor | base | 4/4 | 5/5 | 5/5 | 0/13 | 5/7 | pass |
| constructor | wide | 5/5 | 8/8 | 7/7 | 0/33 | 7/7 | pass |
| constructor | repo | 11/11 | 10/10 | 9/9 | 0/98 | 9/12 | pass |

The `current` rows for base and repo equal the first gate's numbers above (sites 4/4 and 11/11, static recall 5/5 and
9/9, false reachable 0/13 and 0/98, overall recall 5/7 and 9/12). One input changed: `gate_skills.json` evidence for
`profile-report` pointed at `profile_report.py:52`, a line that had moved; it now points at `:20` (`def main`). The
numbers did not move.

Chosen: `constructor`. Only it passes all three gates; `current` over-reaches on the wide fixture and `calls_only`
loses every method-call pair.

### Links kept, by relation and confidence (wide fixture)

| Candidate | calls | indirect_call | inherits | method | references | uses |
|---|---|---|---|---|---|---|
| current | EXTRACTED 7, INFERRED 5 | INFERRED 2 | EXTRACTED 1 | EXTRACTED 9 | EXTRACTED 4 | INFERRED 1 |
| calls_only | EXTRACTED 7, INFERRED 5 | INFERRED 2 | - | - | - | - |
| constructor | EXTRACTED 7, INFERRED 5 | INFERRED 2 | EXTRACTED 1 | EXTRACTED 2 | - | - |

On this repository `constructor` keeps `calls` (EXTRACTED 5128, INFERRED 74), `indirect_call` (INFERRED 273),
`inherits` (EXTRACTED 58) and 19 EXTRACTED `method` links; `current` keeps 1868 `method` links plus 873 `references`
and 181 `uses` links, 669 of the added links INFERRED.

### Path confidence

False `reachable` pairs under `current` on the wide fixture: W1 to pg-dump and statsd, W2 to pg-dump and statsd, W3 to
statsd (all EXTRACTED, through `method` links from the class to its other methods), and W4 (`describe`, which only names
`Store` in an annotation) to redis, pg-dump and statsd (all INFERRED, through `references`/`uses`). Under `constructor`
there are none. The seven truly reachable pairs under `constructor` are all `path`: six EXTRACTED and one INFERRED
(W3 to pg-dump, a path graphify reports as INFERRED). On this repository the chosen set reaches 9 pairs:
7 EXTRACTED and 2 INFERRED (both `cats`).

### Pairs that differ from their label under `constructor`

| Gate | Journey | Dependency | Label | Call-only | Raw |
|---|---|---|---|---|---|
| base | J1 | stripe-api | reachable, dynamic-import | no_path | no_path |
| base | J1 | statsd | reachable, module-level | no_path | path (structural hint) |
| repo | bump | github-codehost | reachable, dynamic-import | no_path | no_path |
| repo | bump | github-tracker | reachable, dynamic-import | no_path | no_path |
| repo | bump | go-toolchain | reachable, dynamic-import | no_path | no_path |

None on the wide fixture. No false `reachable` on any gate.

### sem

Disagreements between graphify's site attribution and sem's innermost function or class: base 0/4, wide 1/5, repo 0/11.
The wide disagreement is the JavaScript `constructor` site (`web/store.js:5`). The earlier decision not to adopt sem
(disagreement above 0.05 on either repository) is not revisited here; 1 of 20 sites overall is 0.05, and the one
disagreement is a JavaScript class-body naming difference.

### Limits that remain

- One synthetic fixture per language. The wide fixture has one class per language with two or three methods; it shows
  that the set stays quiet there and does not show how it behaves on a large class hierarchy.
- Labels are hand-made.
- "Reaching a class reaches its constructor" holds only for the labels `__init__`, `__new__` and `constructor`
  (`CONSTRUCTOR_LABELS`). The constructors of other languages (Java and Kotlin, Ruby `initialize`, PHP `__construct`,
  Rust `new`) are unmeasured and not followed; the loss is recall, in the safe direction.
- No second real repository (Eric's ruling 9). The repo gate is this repository, Python and shell only.
- The chosen set does not follow a method call on a typed receiver; it reaches a method only through the call link
  graphify draws from the caller to the method. On the wide fixture that was enough (7/7); the kept results do not
  show a case where it is not.

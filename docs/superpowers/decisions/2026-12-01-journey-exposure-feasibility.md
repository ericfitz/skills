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

## This repository (368+ files, commit base f2c6c2d)

| Measure | Threshold | Measured | Pilot | Result |
|---|---|---|---|---|
| Threshold 1: sites resolved / code sites | >= 0.90 | 11/11 = 1.00 | n/a | ok |
| Threshold 2: entries resolved / expected; wrong | >= 0.60; 0 | 10/10 = 1.00; 0 | n/a | ok |
| Threshold 3: static recall | >= 0.90 | 9/9 = 1.00 | 9/9 | ok |
| Threshold 4: false reachable | <= 0.05 | 0/98 = 0.00 | 0/98 | ok |
| Threshold 5: overall recall | >= 0.60 | 9/12 = 0.75 | 9/12 | ok |
| Raw graph: false reachable / overall recall | evidence for Design Change 1 | 0/98 / 9/12 | 0/98 / 9/12 | matches pilot |

Seconds per query: 0.163.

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

## Verdict

PASS on both repositories; sem not adopted. Task 2 may proceed once Design Changes 1 to 4 are approved.

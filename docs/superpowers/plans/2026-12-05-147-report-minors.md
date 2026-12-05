# Plan: #147 deferred minors from the #146 reviews

Issue: https://github.com/ericfitz/skills/issues/147 (body plus the follow-up comment).
Branch: `chore/147-report-minors`. No version bumps.

## Decisions (made by the controller, within the issue's stated options)

- **relates_to over a depends_on pair** (`system.py` ~264): bow the dotted track (keep the information) instead of
  skipping it.
- **Edge kind outside the enum** (`system.py` ~238, ~261): reject with a diagnostic (the repo's
  reject-unrecognized-input rule), on the same `model.diagnostics` path `_dangling` uses. The edge stays in the
  All edges table and is not drawn.
- **Same-column back-edge bow** (`layout.py` ~73): route the bow through the gap between columns so it clears
  every centered station label (clipped to 26 characters) between its ends and the label under its upper end.
  `track_path` takes the column pitch (or a bow width derived from it) from its caller.
- **Manual Safari/Firefox check** stays with the user.

## Task 1: test hygiene (tests only, no product code)

1. `tests/test_run_report_hardening.py` (~446-451): assert that the last stderr line parses as the JSON error.
2. `tests/test_run_report_model.py`: compute the exposure index `k` once (`_first_exposed` and
   `_chaos_exposed_line` share it).
3. `tests/test_run_report_system.py` (~638): replace `"sub" not in tail` with an element assertion.
4. `tests/test_run_report_journeys.py`: cover the non-string station name branch in `journeys.py` route_map
   (label is the id; no `text.name`).
5. `tests/test_run_report_journeys.py` (~104): `next(iter(t.classes))` instead of `t.classes.pop()`.
6. `tests/test_run_report_whole.py`: show the exposure `<ul>` assertion is not vacuous at its own line.
7. `tests/test_run_report_whole.py` `test_every_raw_control_points_at_its_record`: replace the
   `split(", ")` pointer parsing and the shape-based matrix detection with exact parsing/markers.
8. `tests/test_report_skills.py` (~493): make the input-count assertion non-tautological; (~546-548) drop the
   dead `stop` assignment.
9. `tests/test_exposure_gate.py` (~364-368): the pin test names `README.md:88`; parse `path:line` strictly.

## Task 2: report code fixes (TDD: each fix gets a failing test first)

1. `report/scripts/runreport/frame.py` (~32): rename the boolean `journeys` to `has_journeys`.
2. `report/scripts/runreport/system.py`: a `relates_to` pair also joined by `depends_on` (either direction)
   draws a bowed dotted track that does not share the solid track's path. Regression test on the full fixture
   pair component:api / service:postgres-primary.
3. `system.py` / `model.py`: an edge whose `kind` is neither `depends_on` nor `relates_to` produces a
   diagnostic naming the input file, JSON path and the kind; it is not drawn; it is still listed in All edges.
4. `report/scripts/runreport/layout.py`: same-column back-edge bow clears labels (decision above). Test by
   sampling the cubic(s) and asserting horizontal clearance from the column x over the label bands; update the
   existing `test_track_path_shapes` expectations.

## Task 3: chaos-plan prose wrap

1. Reflow `test-integration/skills/chaos-plan/SKILL.md` lines 139-186 to the house wrap width used for
   Phases 1-2 in #146, without changing wording.
2. Extend the existing wrap-width test to cover the whole file.

## Exit criteria

The five CI checks in CLAUDE.md, then a whole-branch review, merge into `main` locally, push `main`, close #147
with the manual-check item split out to a new issue.

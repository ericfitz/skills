# discover: dynamic-loading sites and scan provenance (#56, #55) — design

Date: 2026-11-30. Issues: ericfitz/skills#56 (record dynamic-loading sites in layer 1)
and ericfitz/skills#55 (carry scan provenance through the merge). Both are follow-ups
from the whole-branch review of ericfitz/skills2#49. The issue text uses the old
`dependency-model/...` paths; everything below uses the current `discover/...` paths.

Plan: `docs/superpowers/plans/2026-11-30-discover-dynamic-loading-and-provenance.md`.

## Decisions

### Human decisions (Eric, 2026-11-30)

- **H1. No version moves.** The `synthesis` contract (and every other contract) stays at
  `contract_version` `1.0.0`; every new field is additive and optional; no plugin
  version is bumped. Issue #55's criterion "with `contract_version` bumped per the
  versioning policy" is therefore **deferred to productionization**, not met by this
  work.
- **H2. Autonomous execution.** The remaining design calls were made by the agent and
  are listed below as agent decisions, each with the alternatives considered, so they
  can be revisited.

### Agent decisions

Each was made under H2. "Alternatives" lists what was rejected and why.

**Dynamic loading (#56)**

- **A1. The dynamic-loading scan covers Java, Kotlin, C and C++ in addition to Go,
  JS/TS and Python — for this one finding only.** D9 limits source-literal scanning to
  Go, JS/TS and Python (`discover/scripts/depscanlib/source.py:1-7`, `:14-24`), and
  Java and C are only counted as skipped (`source.py:28-50`). But #56 names JDBC driver
  registration and `dlopen`, which exist only in those languages. So `dynamic_loads`
  alone is also matched in `.java`, `.kt`, `.c`, `.h`, `.cc`, `.cpp`, `.hpp`.
  `SOURCE_LANGUAGES` is unchanged, those files are still counted in `coverage.skipped`,
  and `coverage.confidence` is computed exactly as today. **This is a narrow widening
  of D9 and the decision most worth a second look.**
  Alternatives: (a) stay inside D9 and record JDBC and C `dlopen` as uncovered — smaller,
  but leaves two of the four mechanisms the issue names unmet; (b) promote Java and C to
  full source languages — far larger, and reopens D9's reasoning for no gain here.
  *Later agent decisions during implementation (not part of the approved design):*
  the Python patterns also match a bare `import_module(` and `windll.LoadLibrary(`;
  every pattern tolerates whitespace before `(`; and a block comment before a
  string literal still counts as literal. `.kts`, `.cxx` and `.hh` were tried and
  reverted, because adding them to `OTHER_LANGUAGES` changed `coverage.confidence`;
  they are listed as known misses in `dynamic-loading-signatures.md`.
- **A2. A scan record carries no argument text.** Each `dynamic_loads` record is
  `{kind, call, file, line, language}` (plus the `path_class` every finding gets,
  `discover/scripts/depscanlib/report.py:57-58`). `call` is the fixed callee name the
  pattern matched (`Class.forName`, `require`), never the arguments.
  `DriverManager.getConnection(url, user, "password")` would otherwise put a credential
  in the index, and `_trim_raw` (`source.py:66-71`) cuts only at `;` and comment
  markers. Alternative: a `raw` field like `resilience_calls` — rejected for that leak.
- **A3. Four kinds.** `dynamic-import`, `native-library`, `reflective-class`,
  `jdbc-driver`. One enum, used by the scan and by the package contract, pinned in both
  by one test. Alternative: one kind per API — more values, no consumer distinguishes
  them.
- **A4. `SKIP_REASON` is reworded** from "source-literal scanning covers go, js,
  python, and ts only" (`source.py:52`) to "env_refs and resilience_calls scanning
  covers go, js, python, and ts only", because after A1 the old text is false for Java
  and C. Alternative: leave it — one fewer pinned test to touch
  (`tests/test_depscan_source.py:188`), but a stale claim in every scan output.
- **A5. `scan_version` stays `1.3.0`** (`discover/scripts/depscanlib/__init__.py:7`;
  pinned at `tests/test_depscan_cli.py:56` and `:107`). The project rule is to ask
  before bumping any version, and H1 moves none. Because the version cannot tell an old
  index from a new one, the `package` skill treats a **missing** `findings.dynamic_loads`
  key as "not scanned" (an assumption), distinct from an empty list. A run dir is keyed
  on repo and commit and reused (`discover/scripts/depscanlib/run.py:97-99`;
  `discover/skills/package/SKILL.md:42-44`), so an index written by an older scanner is
  a real case. Alternative: bump to `1.4.0` — needs Eric's approval; **open question
  for Eric**.
- **A6. `package` records sites in a new optional `details.loading_sites[]`**, each
  `{kind, evidence: ["file:line", ...]}`. The entry's own `evidence` stays a bare file
  path, because syft reports file-level locations only
  (`discover/references/contracts/package.schema.json:4`;
  `discover/skills/package/SKILL.md:122-123`). Alternatives: put `file:line` strings in
  `evidence` — mixes two evidence shapes in one array and breaks the documented rule; a
  boolean `dynamically_loaded` — carries no line to cite, which is the whole gap.
- **A7. The `package` skill attributes each site to a package by reading the code; a
  site it cannot attribute becomes an assumption.** A computed `require(name)` names no
  package. Only `path_class: first-party` sites are used. No package entry is ever
  invented for a site (a `dlopen`ed system library that syft did not catalogue is an
  assumption, not an inventory entry). Alternatives: a deterministic name-to-package
  script — module-to-distribution naming differs per ecosystem and would be wrong
  silently; a contract-level list of unattributed sites — a new structure when
  `assumptions[]` already exists for exactly this.
- **A8. The condition needs an anchor, so `package` links a dynamically loaded package
  to the component whose code holds the site** (`related_ids: ["component:<slug>"]`,
  from `ids.json`). Health is keyed on anchors (`discover/scripts/depgraphlib/health.py:23-28`).
  A dynamically loaded package linked to no anchor lands in `unattached`, exactly like
  any other failable dependency (`health.py:192-194`), and `synthesize` already records
  an assumption for those (`discover/skills/synthesize/SKILL.md:146-148`).
  Alternative: make a package an anchor — changes the health contract's keying.
- **A9. `health.py` emits the condition mechanically.** A `run` package with at least
  one loading site contributes `presence`, with the sites' `file:line` as the condition
  evidence. The `synthesize` skill no longer adds it by hand
  (`discover/skills/synthesize/SKILL.md:141-145` today). A `build` package never
  contributes. A site evidence string without a line number is rejected (exit 2).
  Alternative: keep it as skill prose — not testable, so the fixture pairing the issue
  asks for could not be pinned.
- **A10. `package` now writes `scan` in its envelope**, because it reads the shared
  scan's `findings.dynamic_loads`. Today it writes `scan: null`
  (`discover/skills/package/SKILL.md:51-53`;
  `discover/references/contracts/discovery.schema.json:33`). For `package` the
  confidence qualifies only the loading sites; the inventory is syft's, and the report
  says so. Alternative: keep `null` and convey a partial scan through assumptions only —
  keeps the two issues independent, but a partial scan makes "no loading site found"
  unsettled, which is exactly what #55 exists to state.
- **A11. A new reference, `dynamic-loading-signatures.md`, documents the patterns and is
  pinned to the code by a test**, following `resilience-signatures.md` and
  `tests/test_dependency_model_references.py:94-124`. Alternative: add the tables to
  `resilience-signatures.md` — one fewer file, but that page is the spec for a
  different table with a different language set.

**Provenance (#55)**

- **A12. Provenance lives at `inventory.provenance.<category>`.** `depgraph.py` passes
  the merged document through as `inventory` (`discover/scripts/depgraph.py:101-102`)
  and `synthesize` takes `inventory` unchanged
  (`discover/skills/synthesize/SKILL.md:68`), so the field reaches the contract with no
  copying step for an LLM to get wrong. Alternatives: inside each category block —
  those six schemas are shared with the `discovery` envelope, where `scan` already
  exists at the top level, so the same fact would have two homes; a top-level contract
  key — the skill would have to copy it by hand.
- **A13. Only `confidence` is carried.** `target` is already enforced equal across
  envelopes (`discover/scripts/depgraphlib/merge.py:21-23`) and is a top-level field of
  the contract, so a per-category copy is redundant. `seeded_by` is a free-text label
  that is deliberately not validated (`tests/test_dependency_model_contracts.py:96-104`),
  no report rule depends on it, and it would need its own conflict rule. `scan_version`
  is the same for every envelope of a run. The entry is an object, so any of these can
  be added later without a breaking change. Alternative: carry all four — more schema
  and three more conflict rules for no stated consumer.
- **A14. Precedence: the least confident value wins.** Total order, weakest first:
  `low`, `partial`, not stated (`null`), `high`. `high` survives only when every
  envelope for the category states `high`. This mirrors `failed` never being
  downgraded (`merge.py:30-31`). An unrecognized value is rejected (exit 2), per the
  reject-by-default rule. Alternatives: first or last envelope wins — order-dependent;
  treat an unrecognized value as not stated — silently accepts a typo.
- **A15. Skills copy the confidence unchanged from the scan index.** No skill may raise
  or lower it. Alternative: let a skill downgrade for its own gaps, as `stack` does —
  mixes scan coverage with skill judgment in one field.
- **A16. The report states non-`high` confidence in three places** (provenance line,
  the category's own subsection, a caveat on the health section), and reads a missing
  entry as "not recorded", never as `high`. For `package` the subsection wording
  differs (A10). Alternatives: the provenance line only — a reader of one category's
  list would not see it; a flag on every health condition — repeats one fact per row.
- **A17. The worked example uses `partial` for every scan-reading category.** One run
  has one scan, so mixed values in one example would show something a real run cannot
  produce. Alternative: one `partial` category beside a `high` one — a clearer contrast,
  but not what the scripts emit.
- **A18. The provenance schema repeats one small object for each of the six
  categories**, because the validator rejects `#` fragment refs
  (`discover/scripts/validate.py:45-46`), so `$defs` is unavailable. Alternative: a new
  shared fragment file — one more contract file for an eight-line object.

**Cross-cutting**

- **A19. Order: #55 first (Tasks 1-4), then #56 (Tasks 5-9).** #56's `package` change
  (A10) builds on the "every scan-reading skill writes `scan`" rule #55 introduces.
  Tasks 6 and 9 therefore edit artifacts #55 creates (the `scan` rule, the example's
  `provenance.package`, the report's confidence wording), so the two issues are not
  fully separable in review. Alternative: #56 first, as the issues are numbered —
  `package` would read the shared scan for several tasks while still writing
  `scan: null`.
- **A20. The existing drift in the worked example's `health[]` is left alone.** See
  Findings. Alternative: regenerate `health[]` from `health.py` and pin it, as `graph`
  is pinned — worthwhile, but it rewrites example content unrelated to either issue,
  so it is a follow-up.

## Findings from the code read

- **Nothing tells the five scan-reading skills to write `scan`.** `service`, `config`,
  `security`, `platform` and `network` say only to copy `target` and `ref`
  (`discover/skills/service/SKILL.md:48-50`; lines 45-47 of the other four). `scan` is
  optional in the envelope schema (`discovery.schema.json:6`, `:31-39`), and the five
  scan-reading examples each show `"scan": { "scan_version": "1.0.0", "confidence": "high" }`
  on line 5 (`package.example.json:5` is `"scan": null`).
  A skill that imitates the example writes `high` without looking. Carrying the field
  through the merge is worthless until this is fixed, so the fix is part of #55.
- **`synthesis.example.json`'s `health[]` is not what `health.py` produces.** Running
  `derive_health` over the example gives a different result: the example has an
  `upstream_health` condition on `network:postgres-5432`, `"5s"` where the script
  emits `"timeout: 5s"`, and different evidence on the network `presence` condition.
  Only `graph` is pinned to script output
  (`tests/test_dependency_model_contracts.py:370-375`). This predates both issues and
  is out of scope (A20); it should be filed as its own issue.
- **Baseline.** `uv run pytest -q` passed in full (190 seconds) with `main` at `0477839`.
  `main` moved to `30862c6` while this was written. That range changes
  `discover/skills/package/SKILL.md` (four lines added), `pkglifecycle.py` and its
  tests, and one unrelated `README.md` paragraph; the README bullets cited here did not
  move. Every `file:line` in this spec and in the plan was checked against `30862c6`.

## Part 1 — scan provenance (#55)

### Current behavior

`merge_envelopes` returns `{"categories": ...}` and nothing else
(`discover/scripts/depgraphlib/merge.py:14-40`). The envelope's `scan` and `seeded_by`
(`discovery.schema.json:22-39`) are read by nothing. The scan's own confidence is
`low` for an empty tree, `partial` when any source language went unscanned, else
`high` (`discover/scripts/depscanlib/report.py:27-37`).

### Merge

`merge_envelopes` returns `{"categories": {...}, "provenance": {...}}`. `provenance`
has one entry per key in `categories`: `{"confidence": "high" | "partial" | "low" | null}`.

- An envelope's stated confidence is `scan.confidence`. A missing `scan` key or
  `scan: null` is "not stated" (`null`).
- A `scan` that is present and not `null` must be an object whose `confidence` is one
  of the three values. Anything else (`"medium"`, a bare string, an object with no
  `confidence`) raises `InvalidProvenanceError`, a `ValueError` subclass whose message
  names the envelope's categories and the offending value.
- An envelope's confidence applies to every category it populates. When several
  envelopes populate one category, A14's order decides.
- `depgraph.py` catches the error and exits 2 with
  `{"error": "invalid scan provenance: ..."}`, alongside the existing handlers
  (`discover/scripts/depgraph.py:81-94`).

The function stays pure: the same envelopes in any order give the same output.

### Contract

`synthesis.schema.json` gains an optional `inventory.provenance` object
(`inventory` is at `discover/references/contracts/synthesis.schema.json:37-55`):
`additionalProperties: false`, one optional property per category, each
`{"type": "object", "additionalProperties": false, "required": ["confidence"],
"properties": {"confidence": {"enum": ["high", "partial", "low", null]}}}`. The
description states the precedence rule and that an absent entry means "not recorded".
`inventory.required` stays `["categories"]`, so a 1.0.0 document without `provenance`
still validates (H1).

Schema text must avoid the substrings banned at
`tests/test_dependency_model_contracts.py:273` and `:282` — notably `ping` (so no
"mapping", "skipping", "keeping") and `priority`. Write "precedence".

The worked example gains `provenance` with `service` and `network` at `partial` and
`package` at `null`, plus one `network` assumption saying why the scan was partial.

### Skills

- `service`, `config`, `security`, `platform`, `network`: after the "copy `target` and
  `ref`" sentence, set the envelope's `scan` to the index's `scan_version` and
  `coverage.confidence`, copied unchanged, never taken from the example.
- `synthesize`: `inventory.provenance` is carried unchanged with the rest of
  `inventory`; a confidence is never raised. If `depgraph.py` exits 2 with
  `invalid scan provenance`, correct the saved envelope's `scan` from
  `<run_dir>/depscan.json` and re-run. The prose summary names every category whose
  confidence is not `high`.
- `dependency-report` (prose-only; `discover/skills/dependency-report/SKILL.md:46-86`):
  - Provenance line: also names every category whose confidence is not `high`, with the
    value, or "not recorded".
  - Inventory summary: a non-`high` category opens with its scan confidence and that
    the list may be incomplete. An empty list from such a scan is "none found", never
    "none".
  - Health definitions: when any category is not `high`, one sentence says the
    conditions come from an inventory with those categories and that a missing
    condition is not evidence that none exists.
  - Rule: a missing `provenance`, a missing entry, or `null` is "not recorded" and is
    never read as `high`. A low-confidence result is never presented as settled.

### Derived documents

`running-discovery.md:136-148` says "No conflict resolution is needed"; it gains the
two precedence rules (`failed`, least-confident). `docs/ARCHITECTURE.md` (the
`synthesize` and `dependency-report` rows at `:191-192` and the paragraph at
`:196-209`) and the `README.md` bullets for `synthesize` and `dependency-report` say
that scan confidence is carried and stated. The Mermaid graph gains no edge, so it is
not re-rendered.

## Part 2 — dynamic-loading sites (#56)

### Current behavior

Every package is treated as bundled: `_kind_for` returns `None` for the whole category
(`discover/scripts/depgraphlib/health.py:35-36`), and the module says why
(`health.py:7-10`). `synthesize` may add the condition by hand "only when one appears
in the evidence this skill can read", and records an assumption otherwise
(`discover/skills/synthesize/SKILL.md:141-145`); `definitions.md:125-130` says the
same. That assumption-when-nothing-is-found behavior is the minimal fix and **stays**.

### Scan

`scan_source` (`discover/scripts/depscanlib/source.py:174-194`) returns a third list,
`dynamic_loads`, and `EMPTY_FINDINGS` (`report.py:15-24`) gains the key. Matching is
line-based, like every other source pattern. Patterns (verified against sample lines
while writing this spec):

| Language | Pattern | `call` | `kind` |
|---|---|---|---|
| Python | `importlib.import_module(` | `importlib.import_module` | `dynamic-import` |
| Python | `__import__(` | `__import__` | `dynamic-import` |
| Python | `CDLL(` or `cdll.LoadLibrary(` | as matched | `native-library` |
| Go | `plugin.Open(` | `plugin.Open` | `native-library` |
| JS/TS | `require(` whose argument is not one plain string literal | `require` | `dynamic-import` |
| JS/TS | `import(` whose argument is not one plain string literal | `import` | `dynamic-import` |
| JS/TS | `process.dlopen(` | `process.dlopen` | `native-library` |
| Java, Kotlin | `Class.forName(` | `Class.forName` | `reflective-class` |
| Java, Kotlin | `DriverManager.getConnection(` or `DriverManager.registerDriver(` | as matched | `jdbc-driver` |
| C, C++ | `dlopen(` | `dlopen` | `native-library` |

A "plain string literal" is `"..."`, `'...'`, or a backtick string with no `${`. So
`require("express")` is not a site and `require(name)`, `require("./p/" + name)` and
``require(`./p/${name}`)`` are. A `require(` with nothing after it on the line is not
matched (a multi-line call is a silent miss, as documented for the other patterns in
`resilience-signatures.md`). `x.require(` and `require.resolve(` are not matched.

The scan stays static and read-only: it adds regular expressions over text it already
reads. Nothing is executed, resolved, or loaded.

### Contract

`package.schema.json`'s `details` (`:17-38`, `additionalProperties: false` at `:20`)
gains optional `loading_sites`: an array of
`{"kind": <the four-value enum>, "evidence": [<"file:line">, ...]}` with
`additionalProperties: false`, both fields required, and `evidence` `minItems: 1`. The
description says an absent or empty list means no site was tied to this package —
never that it is confirmed statically linked. The validator has no `pattern` keyword
(`discover/scripts/validate.py:84-128`), so the `file:line` shape is enforced in
`health.py` instead (below).

`discovery.schema.json:33` drops "null for the package category"; `scan` is null only
when a skill read no shared scan.

`package.example.json` keeps its first dependency unchanged (it is pinned to `build`
at `tests/test_dependency_model_contracts.py:312-316`) and gains a second, dynamically
loaded one with `loading_sites` and a `component:` link; its `scan` becomes an object.
`synthesis.example.json`'s `provenance.package` changes from `null` to `partial` to
match (A10, A17); nothing else in that file changes.

### `package` skill

- Read `findings.dynamic_loads` from the index, keeping `path_class: first-party`.
- For each record, open the file at that line under `scan_root` and decide which
  inventory package the call loads. When exactly one is plainly loaded, add the site to
  that entry's `details.loading_sites` (one item per `kind`, `evidence` the union of
  `file:line`s). Never copy argument text into the contract.
- When the argument is computed, or names nothing in the inventory, record one
  assumption naming the `file:line` and why. Never guess and never invent an entry.
- A missing `findings.dynamic_loads` key means the index predates this finding: record
  one assumption that loading sites were not scanned (A5).
- For each `coverage.skipped` language that `dynamic-loading-signatures.md` does not
  list, record one assumption that its loading sites went unscanned.
- Link a package that has loading sites to the `component:` id whose code holds the
  site, when `ids.json` names one (A8).
- When duplicates merge (`SKILL.md:151-158`), `loading_sites` is the union.
- Write `scan` from the index (A10).
- The "no line number" rule for `evidence` stays; `loading_sites[].evidence` is the one
  place this category carries `file:line`.

### Health

In `discover/scripts/depgraphlib/health.py`:

- `_kind_for`: a `build` dependency gives `None` first, as today. A package gives
  `presence` when it has at least one loading-site evidence string, else `None`.
- `_neighbor_condition` (`health.py:62-72`): for a package, the condition's `evidence`
  is the sorted, de-duplicated loading-site `file:line`s, not the entry's bare path.
  `expectation` is `null`.
- A loading-site evidence string that does not end in `:<digits>` raises
  `InvalidLoadingSiteError` (a `ValueError`) naming the package id and the value;
  `health.py` exits 2 with `{"error": "invalid loading site: ..."}`.
- `unattached` needs no change: a dynamically loaded package with no anchor link now
  passes `_stands_alone` (`health.py:48-55`) and is listed.

Results by case:

| Package | Linked to an anchor | Result |
|---|---|---|
| `run`, has a loading site | yes | `presence` on that anchor, citing the site |
| `run`, has a loading site | no | listed in `unattached`; `synthesize` records the assumption |
| `run`, no loading site (bundled) | either | nothing |
| `build`, has a loading site | either | nothing |

### `synthesize`, definitions, report

- `synthesize` step 3: packages are "never a condition" only without a loading site; a
  dynamically loaded package is listed under `presence`. Step 4: the script emits that
  condition and the skill never adds one by hand. When no package in the inventory has
  a loading site, the skill still records the assumption (the minimal fix): every
  package was treated as bundled, and a site the line-based patterns do not match is
  not ruled out. The phrases pinned at `tests/test_dependency_model_coupling.py:266-275`
  ("fail independently while the process is up", "not by `lifecycle`", "bundled",
  "dynamically loaded", "loading site") stay.
- `definitions.md:125-130`: the bullet now says where the site is recorded and that the
  assumption applies when none is found.
- `dependency-report`: for `package`, the generic "the list may be incomplete" sentence
  is replaced, not extended: a non-`high` confidence qualifies only its loading sites,
  and the inventory itself is syft's and is not called incomplete on that account.

### Fixture pairing

`tests/fixtures/dependency_model/dynamic_loading/` holds a `package` envelope (one
dynamically loaded package, one bundled, both linked to the same component so the
loading site is the only difference) and a topology with that component. One test
builds the matching source tree, scans it, checks that every loading-site evidence in
the envelope is a first-party `dynamic_loads` record in the scan, runs `depgraph.py`
and `health.py`, and asserts: the dynamically loaded package yields one `presence`
condition citing the site, and the bundled one yields none. The envelope stands in for
the `package` skill's attribution step, which is an LLM step and cannot be run in a
test.

### Derived documents

`running-discovery.md` ("What depscan does not extract", `:68-82`) gains the
dynamic-loading limits. `resilience-signatures.md:9-12` and `:114-124` say source-literal
matching is bounded to three ecosystems; they gain a pointer saying `dynamic_loads` has
its own language set, documented in the new reference. `docs/ARCHITECTURE.md:185` (`package` consumes the
`depscan.py` index), `:191` and the paragraph at `:196-209`; `README.md` bullets for
`package` and `synthesize`. No Mermaid edge changes. No frontmatter changes, so the
Codex manifests are unaffected (`scripts/gen_codex_manifests.py:48`, `:123-126` read
only `disable-model-invocation` and `plugin.json`).

## State and re-runs

- Both scripts stay pure functions of their inputs: a second run over the same
  envelopes gives byte-identical output.
- A reused run dir may hold an index without `findings.dynamic_loads` or envelopes
  without `scan`. Neither is an error: the first becomes a `package` assumption (A5),
  the second a `null` confidence that the report states as "not recorded".
- `depscan.py --write` overwrites `depscan.json` on every run
  (`discover/scripts/depscan.py:61-62`), so re-scanning replaces a stale index.

## Acceptance criteria

| Issue | Criterion | Met by |
|---|---|---|
| #55 | Schema carries per-category provenance | `inventory.provenance.<category>.confidence` (A12, A13) |
| #55 | `contract_version` bumped | **Deferred** (H1) |
| #55 | `merge_envelopes` propagates | Part 1, Merge |
| #55 | Stated precedence rule | A14 |
| #55 | Report states non-`high`; never settled | Part 1, Skills |
| #55 | Worked example shows a non-`high` case | A17 |
| #56 | Scan surfaces loading sites with `file:line` | Part 2, Scan |
| #56 | `package` records a site in `details` with the line | A6 |
| #56 | `synthesize` emits the condition from real evidence | A9 |
| #56 | Fixture pairs dynamic with bundled | Part 2, Fixture pairing |

## Out of scope

- Bumping `contract_version`, `scan_version`, or any plugin version (H1, A5).
- Carrying `seeded_by`, `target` or `scan_version` per category (A13).
- Regenerating the worked example's `health[]` (A20).
- Multi-line call matching, comment stripping, or any language beyond A1's list.

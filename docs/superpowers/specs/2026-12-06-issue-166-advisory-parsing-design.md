# Issue #166 advisory parsing — design

Date: 2026-12-06. Issue: #166. Plan: `docs/superpowers/plans/2026-12-06-issue-166.md`. All line numbers are at
`main` commit `c2d637e`.

## Intent

A headless `dependencies:bump` run listed 38 Go packages under "security advisories with no fixed version". None
of the 38 was a vulnerability in that project. The Go audit parser reports the vulnerability database's catalog
records and never reads govulncheck's findings, so it has no current version, no fixed version and often the
wrong module name. This design fixes that parser and every other place found where an audit or alert source loses
or misreads the fixed version, the current version or a failure.

## Rulings

No human decision has been made on this design. The controller agent ruled on the points below under Eric
Fitzgerald's standing autonomy grant. Each is a **Controller ruling (agent, unconfirmed)** and is labeled so where
it is applied.

1. **Controller ruling (agent, unconfirmed): `Advisory` gains an optional `meta` dict.** The Go adapter sets
   `meta["needsPlan"]`, with a reason, for standard-library and toolchain findings. `categorize` routes on it
   without provider knowledge.
2. **Controller ruling (agent, unconfirmed): every govulncheck finding counts**, whatever its level. The level
   (module, package or symbol) is recorded in `meta`. It goes into a reason text only if that is cheap.
3. **Controller ruling (agent, unconfirmed): the version-ordering guard lives in shared `categorize.py`**, with
   the reason "cannot order". It moves the `1.0` against `1.0.0` and `2.0.0` against `2.0.0rc1` cases to Needs
   Plan; that is accepted as conservative.
4. **Controller ruling (agent, unconfirmed): four other instances are fixed in #166.**
   - `python.py:237`: choose the fix on the installed release line, meaning the lowest fix version that is at
     least the current version; if there is none, the highest. Never report "already fixed" while the current
     version is below every same-line fix.
   - `node.py`, npm v7 shape: `fixAvailable: true` must not give "no fix". The vulnerable package's fixed version
     is read from the advisory's `via` entries or `range`. A `fixAvailable` object's `version` belongs to
     `fixAvailable.name` and must not become the vulnerable package's `fixed`. `current` is recovered where the
     data allows.
   - `go.py:380-381`: a non-zero govulncheck exit with no findings is an audit error, not a clean audit, and is a
     visible failure.
   - `codehosts/github.py:171`: `--paginate` and `state=open`.
5. **Controller ruling (agent, unconfirmed): two follow-ups stay out of #166** and are filed as issues by the
   controller: `pnpm audit` exiting 1 with empty stdout read as no advisories, and the CI bump step running
   without `GH_TOKEN`.
6. **Controller ruling (agent, unconfirmed): no plugin or contract version moves.**
7. **Controller ruling (agent, unconfirmed): open point 1 is ruled into #166, Task 1.** A record with bump `none`
   that is not a replace target and has an advisory is not skipped and not marked as recorded; its advisory goes
   through `_place_advisory` like one with no record. A record with no advisory, and a replace target, behave as
   today. Reason: after Part B, the recorded GO-2022-0493 finding on a pseudo-version record would otherwise be
   hidden in Skipped. Follow-up 4 is therefore not filed.
8. **Controller ruling (agent, unconfirmed): open point 3 is ruled into #166, Task 4.** When every readable fix is
   below the installed version, `pick_fix` returns `""` and `parse_audit` sets `meta["fixNote"]` to
   `f"pip-audit lists no fix at or above {current}; highest listed fix {highest}"`, so the advisory is Needs Plan,
   never "already fixed". Reason: pip-audit reports the installed version as vulnerable, so "already fixed" is a
   wrong answer; the case is cheap to build and is unit-tested on a constructed audit document because no
   recording has it.
9. **Controller ruling (agent, unconfirmed): open points 2 and 4 stay out of #166** and are filed as follow-ups
   (the npm registry lookup; re-recording the Go fixtures with govulncheck v1.10.0).
10. **Controller ruling (agent, unconfirmed): the npm "fix exists above X" note needs a fix on offer.** Part E,
    step 5 sets `meta["fixNote"]` to "fix exists above X" only when `fixAvailable` is `true` or an object. When it
    is `false` or absent, no note is set and the reason stays "security advisory with no fixed version". Reason:
    a `<=X` bound is also the shape of an advisory with no patched release, and npm then offers no fix; the note
    would claim a fix nobody named. Changes the third bullet of step 5 (whole-branch review, Important 2).
11. **Controller ruling (agent, unconfirmed): an npm own-package fix not above the installed version is not a
    fix.** When `fixAvailable` names the package itself at a version not above a readable `current`, npm's remedy
    is a downgrade or a no-op. `fixed` stays `""` and `meta["fixNote"]` is `npm audit offers <name>@<version>, not
    above the installed <current>`, so the advisory is Needs Plan, never Skipped as "already fixed". Applies in
    step 4 and step 5 (whole-branch review, Important 1).

Everything else in this document is a call by the design agent, marked **agent call, unconfirmed** and listed
again under "Agent calls for Eric to confirm". Where a ruling meets evidence that limits it, the section
"Where the rulings meet the evidence" says so.

## Non-goals

- No change to how an advisory attached to an update record is bucketed (`categorize.py:149-174`).
- No change to the pnpm audit shape (`node.py:153-172`); it reads the recorded output correctly.
- No registry lookups to find a fixed version the audit tool does not name.
- No version bump, no pull request, no change to any other plugin.

## Evidence gathered for this design

Recorded on 2026-12-06 with go 1.27.4, govulncheck v1.9.0 (database last modified 2026-12-04T21:12:45Z), npm
11.19.1, pnpm 9.15.9, pip-audit run through `uvx`, gh 2.106.1. The recordings and the scripts that made them are
in the investigation's scratch directory, which the plan names; the plan copies the ones that become fixtures.

How each recording was made, so that it can be made again if the scratch copy is lost (advisory databases move;
a later recording lists more advisories and the expected values in the tests move with it):

| Recording | Made by |
|---|---|
| Go, findings | A module with `require github.com/gin-gonic/gin v1.6.3` whose `main` calls `gin.Default`, `Context.FileAttachment`, `Context.ClientIP` and `Engine.Run`; `go mod tidy`; `govulncheck -json ./...` |
| Go, standard library | The same module with `GOTOOLCHAIN=go1.26.4 govulncheck -json ./...` |
| Go, no fix | A module with `require gopkg.in/square/go-jose.v2 v2.6.0` whose `main` calls `jose.ParseEncrypted` and `Decrypt` |
| Go, catalog only | `ericfitz/tmi` at commit `f4b8b204a336c9ed56302d2538b5b3228c1d8e9c`, `govulncheck -json ./...` |
| Go, database unreachable | A scan while `vuln.go.dev` could not be reached (not reproduced on purpose; an unreachable `-db` URL should give the same three messages) |
| npm, first | `npm install lodash@4.17.15 --package-lock-only`, `npm install express@4.17.1 --save-exact --package-lock-only`, `npm audit --json` |
| npm, second | `npm install cookie-parser@1.4.6 --save-exact --package-lock-only`, `npm audit --json` |
| pnpm | The first npm `package.json`, `pnpm install --lockfile-only`, `pnpm audit --json` (comparison only, not a fixture) |
| pip-audit | `django==4.1.0` and `jinja2==3.1.2` in `requirements.txt`; `uvx pip-audit --format json --no-deps --disable-pip -r requirements.txt` |

- **The run, reproduced.** The affected project at the run's checkout commit, scanned with `govulncheck -json
  ./...`: 352 `osv` messages and 0 `finding` messages, on darwin/arm64 and with `GOOS=linux GOARCH=amd64`.
  Feeding that stream to `parse_vuln`, with a live `go list -m -u all` through the adapter, into `categorize`
  gives 38 "security advisory with no fixed version", 7 security fixes, 45 safe updates and 1 major: the run's
  plan exactly. With the fix prototyped, the same inputs give 0 advisories, 52 safe updates and 1 major.
- **What govulncheck emits.** An `osv` message is a database record. One is emitted for every record of every
  module in the build, whatever version is in use: a module requiring `github.com/gin-gonic/gin v1.6.3` produced
  189 distinct `osv` messages, 185 of them with no finding (GO-2020-0001 is fixed in gin 1.6.0; 180 are
  standard-library records that do not apply to go1.27.4). A `finding` message is the verdict:

  ```json
  {"finding": {"osv": "GO-2023-1737", "fixed_version": "v1.9.1",
               "trace": [{"module": "github.com/gin-gonic/gin", "version": "v1.6.3"}]}}
  ```

  Each finding is repeated at up to three levels: frame 0 has `module` and `version` only (module level), then
  also `package` (package level), then also `function` (symbol level, with the call trace behind it). Module,
  version and `fixed_version` are the same at every level.
- **A finding with no fix has no `fixed_version` key.** GO-2024-2631 in `gopkg.in/square/go-jose.v2 v2.6.0`.
  That record's `affected[0]` is `github.com/go-jose/go-jose/v4` with a fix `4.0.1`: reading the fix from
  `osv.affected[0].ranges` would name the wrong module and a fix that does not apply.
- **`affected[0]` is not the module in the build.** GO-2022-0493 lists `stdlib` first and `golang.org/x/sys`
  second; the finding's module is `golang.org/x/sys`. Twelve of the 38 names in the run are not modules in that
  project's build at all.
- **A standard-library finding.** Under go1.26.4: `"trace": [{"module": "stdlib", "version": "v1.26.4"}]`,
  `"fixed_version": "v1.26.5"` or `"v1.26.6"`. `go get stdlib@v1.26.6` fails with `malformed module path
  "stdlib": missing dot in first path element`. The database index also has a module named `toolchain` (45
  records, for the go command); no recording contains a finding for it.
- **Pseudo-versions.** `golang.org/x/sys` at `v0.0.0-20200116001909-b77594299b42` with the fix
  `v0.0.0-20220412211240-33da011f77ad`: `parse_semver` reads both as `(0, 0, 0)`, `classify_bump` returns
  `none`, and `categorize.py:121-122` skips the advisory as "already fixed".
- **govulncheck failure.** When it could not reach the database (govulncheck v1.10.0, `dial tcp ... i/o
  timeout`) it exited 1 with three messages on stdout (`config`, `SBOM`, `progress`) and the error on stderr.
  With `-json` it exited 0 on every successful scan recorded, findings or not.
- **npm 11 `npm audit --json`** for `express@4.17.1` (exact) and `lodash@^4.17.15` locked at `4.17.15`:
  - `lodash`: `"fixAvailable": true`; its `via` ranges are `<4.17.21`, `>=3.7.0 <4.17.19`, `>=4.0.0 <4.17.21`,
    `>=4.0.0 <=4.17.23`, `>=4.0.0 <=4.17.22`.
  - `qs`, `cookie`, `send`, `body-parser`, `path-to-regexp`, `serve-static`: `"fixAvailable": {"name":
    "express", "version": "4.22.3", "isSemVerMajor": false}`. Today each gets `fixed = "4.22.3"`.
  - A `via` entry is either an object (`name`, `dependency`, `range`, `url`, `severity`, `source`, `title`,
    `cwe`, `cvss`) or a string naming a dependency that carries the vulnerability. No entry names a patched
    version. `range` is the vulnerable range.
  - Each vulnerability has `nodes` (for example `["node_modules/qs"]`), which are keys of `packages` in
    `package-lock.json`, where the installed `version` is.
  - For `cookie-parser@1.4.6`: `cookie-parser` has `"via": ["cookie"]` only (no advisory of its own) and
    `"fixAvailable": {"name": "cookie-parser", "version": "1.4.7"}`; `cookie` has the advisory and the same
    `fixAvailable`.
  - Taking the upper bound of each `via` range that contains the installed version gives, for the six packages
    whose bounds are all `<X`, exactly the highest `patched_versions` that `pnpm audit --json` (pnpm 9.15.9)
    reports for the same dependency tree: `body-parser 1.20.9`, `cookie 0.7.0`, `express 4.20.0`,
    `path-to-regexp 0.1.13`, `send 0.19.0`, `serve-static 1.16.0`. For `qs` and `lodash` the highest bound is
    `<=X`, which says only that the fix is above `X` (pnpm names `qs 6.16.1`).
- **pip-audit** for `django==4.1.0`, `jinja2==3.1.2`: `fix_versions` lists one fix per release line, ascending,
  not filtered by the installed version, for example `["3.2.16", "4.0.8", "4.1.2"]`. In 8 of 27 distinct
  advisories the first entry is below the installed version. In none are all entries below it. Today that one
  advisory alone, with no update record, is skipped as "advisory already fixed (4.1.0 >= 3.2.16)".
- **Dependabot alerts.** `gh api repos/{owner}/{repo}/dependabot/alerts` returns the 30 newest alerts of any
  state (on the affected project: numbers 96 to 127, one of them open). With `--paginate` and `per_page=2`,
  gh 2.106.1 prints one merged JSON array (115 alerts over many pages), not one array per page. The
  `{owner}/{repo}` placeholders are filled when the endpoint has a query string.
- **Existing tests.** `tests/fixtures/bump/govulncheck.json` is hand-written: one `osv` message, no `finding`.
  `tests/test_bump_eco_go.py:93-98` asserts that it yields one advisory, which is the bug. With the fix
  prototyped, the other 313 bump tests pass.

## Root cause

`dependencies/scripts/bumplib/ecosystems/go.py:116-150` (`parse_vuln`):

- `go.py:132-133`: only `osv` messages are read.
- `go.py:135-136`: the package is `osv.affected[0].package.name`.
- `go.py:143-144`: `current=""` and `fixed=""`, always.

`categorize.py:117-118` then sends each advisory with no update record to Needs Plan as "security advisory with
no fixed version", and `categorize.py:170-172` labels any update whose module has a catalog record a security
fix.

---

## Part A: `Advisory.meta`, and three rules in `categorize`

### Contract

`contracts.Advisory` gains `meta: dict = field(default_factory=dict)`, after `location`
(`contracts.py:33-42`). **Controller ruling 1.** `load_advisories` builds from keyword arguments, so a payload
without `meta` still loads. The keys, all optional:

| Key | Type | Set by | Meaning |
|---|---|---|---|
| `needsPlan` | string | Go | The advisory cannot be resolved by applying a version. The value is the reason. |
| `fixNote` | string | Node (npm), Python | What is known about a fix when `fixed` is empty. Replaces the "no fixed version" reason. |
| `level` | string | Go | `symbol`, `package` or `module`: the highest level at which govulncheck reported the module. |
| `fixVia` | string | Node (npm) | `name@version` of the direct dependency npm proposes to change to resolve this advisory, which can be a downgrade. |

`categorize` reads `needsPlan` and `fixNote` only. `level` and `fixVia` travel in the item's `advisory` for the
skill to report. `fixNote` and `fixVia` are **agent calls, unconfirmed**.

### `_merge` (`categorize.py:77-94`)

The merged advisory's `meta` is the union of its advisories' `meta`; for a key set more than once, the first
advisory's value is kept (the same "first known" rule as `current`, `summary` and `location`).

### `_place_advisory` (`categorize.py:97-129`)

The order of rules becomes (new rules in bold):

1. not covered: Needs Plan, "advisory in ..., a separate project this run does not cover" (unchanged).
2. **`meta["needsPlan"]` is a non-empty string: Needs Plan.** Reason: `"<note> (<current> -> <fixed>)"`, with
   `unknown` for an empty `current` and `no fixed version` for an empty `fixed`. **Controller ruling 1.**
3. no `fixed`: Needs Plan. Reason: **`meta["fixNote"]` when it is a non-empty string**, else "security advisory
   with no fixed version".
4. no `current`: Needs Plan, "current version unknown; fixed in ..." (unchanged).
5. **`bump` is `none` and the two versions cannot be ordered: Needs Plan.** Reason: `"cannot order <current>
   and fix <fixed>"`. **Controller ruling 3.** "Cannot be ordered" means `parse_semver(current) ==
   parse_semver(fixed)` while `current.lstrip("v") != fixed.lstrip("v")`.
6. `bump` is `none`: Skipped, "advisory already fixed" (unchanged).
7. the rest (excluded, major, security fix) unchanged.

What rule 5 changes, measured on the prototype:

| current | fixed | Today | After |
|---|---|---|---|
| `v0.0.0-20200116...` | `v0.0.0-20220412...` | Skipped, already fixed (wrong) | Needs Plan |
| `2.0.0rc1` | `2.0.0` | Skipped, already fixed (wrong) | Needs Plan |
| `1.0` | `1.0.0` | Skipped (right) | Needs Plan (accepted, ruling 3) |
| `2.0.0` | `2.0.0rc1` | Skipped (right) | Needs Plan (accepted, ruling 3) |
| `v1.9.1` | `1.9.1` | Skipped | Skipped |
| `1.2.3` | `1.2.3` | Skipped | Skipped |
| `4.1.0` | `3.2.16` | Skipped | Skipped (Part D removes the cause) |

An advisory that matches an update record is not rerouted by any of these rules. A standard-library or toolchain
advisory never has an update record: `go list -m -u all` lists modules.

## Part B: Go `parse_vuln` reads findings

`parse_vuln(json_text) -> list` (`go.py:116-150`) becomes:

1. Read the whole stream. Index `osv` messages by id. Collect `finding` messages.
2. For each finding: `module = trace[0].module`, `version = trace[0].version`, `fixed = fixed_version` or `""`,
   level `symbol` if frame 0 has a non-empty `function`, else `package` if it has a non-empty `package`, else
   `module`. A finding with no `osv` id, no trace or no module raises `ValueError("govulncheck finding without a
   module: <id>")`: it cannot be attributed, and dropping it would read as clean.
3. One Advisory per `(module, osv id)`, in order of first appearance: `package = module`, `current` and `fixed`
   from the first finding of that pair that has them, `ids = [osv id]`, `summary` and `severity` from the indexed
   `osv` record (empty when the record is missing), `source = "govulncheck"`, `ecosystem = "go"`.
4. `meta["level"]` is the highest level over **all** findings of that module (`symbol` over `package` over
   `module`), the same on every advisory of the module, so the merged advisory carries the module's level.
   **Controller ruling 2.**
5. When `module` is `stdlib` or `toolchain`: `meta["needsPlan"] = "Go toolchain advisory; raise the go or
   toolchain directive"`. **Controller ruling 1.**

An `osv` message alone produces nothing. The level is not put into any reason text (**agent call, unconfirmed**):
the three reason strings are asserted by existing tests and the level is already in every item's
`advisory.meta.level`. `SKILL.md` tells the skill to name it in the plan.

The stream reader (`go.py:119-131`) is the same loop as `parse_list_stream` (`go.py:153-180`) and
`parse_modules`; Part B gives it one private generator, `_json_stream`, used by `parse_vuln`. The other two
callers are left alone.

## Part C: a failed govulncheck is an error

`go.py:377-381`, verb `audit`. **Controller ruling 4.**

- govulncheck missing: `[]` (unchanged).
- exit 0: `parse_vuln(stdout)`.
- exit non-zero and `parse_vuln(stdout)` is non-empty: return it.
- exit non-zero and no findings: raise `RuntimeError("govulncheck exited <code> with no findings: <tail>")`,
  where `<tail>` is the last 300 characters of stderr (stdout when stderr is empty), with any `://user:secret@`
  part of a URL replaced by `://***@`. A database mirror URL may carry a credential; a skill never prints one.

How it surfaces: `bump.py:41-45` already turns any adapter exception into `{"error": "RuntimeError: ..."}` on
stderr and exit status 1. `SKILL.md:450` already tells the skill that an audit exiting 1 is an error and never
"no advisories", for the run-files case. Part C makes the Go case the same. The skill re-runs that `audit` once,
then continues with updates (an audit failure never blocks updates) and reports "Go audit failed: <error>;
advisories unknown" in the final report. It never writes "no advisories" for that ecosystem.

## Part D: Python picks the fix on the installed line

`python.py:224-243`. **Controller ruling 4.** New `pick_fix(current: str, fix_versions: list) -> str`:

1. Keep the entries `release_key` can read (`python.py:35-48`).
2. None readable: the first entry, or `""` for an empty list (today's behavior).
3. `current` unreadable: the highest readable entry.
4. Otherwise the lowest entry whose key is at least `release_key(current)`; if there is none, `""` and
   `parse_audit` sets `meta["fixNote"]` (Controller ruling 8).

`parse_audit` uses `pick_fix(dep.version, vuln.fix_versions)`. On the recording: `django 4.1.0` with
`["3.2.16", "4.0.8", "4.1.2"]` gives `4.1.2`; with `["4.2.16", "5.0.9", "5.1.1"]` (no fix on the 4.1 line) gives
`4.2.16`. `categorize` then merges per package to the highest of these, as it does today.

## Part E: Node, npm v7 shape

`node.py:173-196`. **Controller ruling 4**, as far as the data allows (see "Where the rulings meet the
evidence", point 1).

New, module level:

- `lock_versions(lock_text: str) -> dict`: `{package path: version}` from the `packages` map of a
  `package-lock.json` (lockfile version 2 or 3), without the root entry `""`. `{}` when the text is not JSON or
  has no `packages` object.
- `range_fix(rng: str, current: str) -> tuple[str, str]`: `(fixed, above)` for one vulnerable range.
  - Alternatives are split on `||`. An alternative is whitespace-separated comparators, each
    `(<|<=|>|>=|=)?v?MAJOR.MINOR.PATCH(-pre)?(+build)?`. Any other token (a hyphen range, `x`, `^`, `~`, a bare
    operator) makes that alternative unrecognized.
  - With a readable `current`: the alternatives that contain it, comparing `(major, minor, patch)` with
    `_version` (`node.py:215-217`). Without one: the alternative, if the range has exactly one.
  - Exactly one recognized alternative selected: its `<X` comparator gives `(X, "")`; its `<=X` comparator gives
    `("", X)`; no upper comparator gives `("", "")`. Anything else gives `("", "")`.
- `parse_audit(json_text, manager, installed=None)`: `installed` is a `lock_versions` result. The verb `audit`
  passes it for npm (`node.py:481-485`), read from `<root>/package-lock.json`; a missing file is `{}`.

For each entry `name` of `vulnerabilities`:

1. `current`: the lowest readable version among `installed[node]` for `node` in the entry's `nodes`; `""` when
   none is known.
2. `own`: the `via` objects whose `name` is `name`. `ids` are their `url` values (as today).
3. `fixAvailable` is an object naming another package: `meta["fixVia"] = "<name>@<version>"`. Its version is
   never used as `fixed`.
4. `own` is empty (the package is vulnerable only through a dependency, which has its own entry):
   - `fixAvailable` is an object naming this package: emit with `fixed = fixAvailable.version`. Upgrading this
     package is npm's remedy. Exception (ruling 11): when that version is not above a readable `current`, emit
     with `fixed = ""` and the downgrade `fixNote`.
   - otherwise: emit nothing for this entry. **Agent call, unconfirmed.**
5. `own` is not empty: `range_fix` each `own[i].range`. `E` is the highest exact fix, `A` the highest "above"
   bound.
   - `E` exists and (`A` does not, or `A < E`): `fixed = E`.
   - otherwise, `fixAvailable` is an object naming this package at a version above `current` (or `current` is
     unknown): `fixed = fixAvailable.version`. At a version not above a readable `current` (ruling 11): `fixed =
     ""`, `meta["fixNote"] = "npm audit offers <name>@<version>, not above the installed <current>"`.
   - otherwise, `A` exists and `fixAvailable` is `true` or an object (ruling 10): `fixed = ""`,
     `meta["fixNote"] = "fix exists above <A>; npm audit does not name the version"`.
   - otherwise, `fixAvailable` is `true` or an object: `fixed = ""`, `meta["fixNote"] = "fix available; npm
     audit does not name the version"`.
   - otherwise (`fixAvailable` is `false` or absent, whether or not `A` exists): `fixed = ""`, no note. This is
     the real "no fixed version".

Result on the recording, with its lockfile:

| package | current | fixed | meta |
|---|---|---|---|
| `body-parser` | `1.19.0` | `1.20.9` | `fixVia: express@4.22.3` |
| `cookie` | `0.4.0` | `0.7.0` | `fixVia: express@4.22.3` |
| `express` | `4.17.1` | `4.20.0` | |
| `lodash` | `4.17.15` | `""` | `fixNote: fix exists above 4.17.23; ...` |
| `path-to-regexp` | `0.1.7` | `0.1.13` | `fixVia: express@4.22.3` |
| `qs` | `6.7.0` | `""` | `fixNote: fix exists above 6.16.0; ...`, `fixVia: express@4.22.3` |
| `send` | `0.17.1` | `0.19.0` | `fixVia: express@4.22.3` |
| `serve-static` | `1.14.1` | `1.16.0` | `fixVia: express@4.22.3` |

And for the `cookie-parser` recording: `cookie` `0.4.1` to `0.7.0` with `fixVia: cookie-parser@1.4.7`;
`cookie-parser` `1.4.6` to `1.4.7`.

`summary` (the entry's `range`), `severity` and `source` are unchanged. The pnpm branch is unchanged.

## Part F: every open Dependabot alert is read

`codehosts/github.py:166-174` and `parse_alerts` (`github.py:21-55`). **Controller ruling 4.**

- The call becomes `["gh", "api", "--paginate", "repos/{owner}/{repo}/dependabot/alerts?state=open&per_page=100"]`.
- `parse_alerts` accepts one JSON array or several concatenated arrays and flattens them. gh 2.106.1 merges the
  pages into one array; concatenated arrays are accepted so that a gh that prints one array per page is not read
  as an error (**agent call, unconfirmed**; that output was not recorded).
- The `state != "open"` filter stays.
- A failed call still returns `[]` (follow-up, ruling 5).

---

## Edge cases

- **Second run, overlapping runs, leftovers.** Every change is a pure function of one tool's output, or one
  read-only subprocess call. Nothing is written, locked or left behind.
- **`osv` after its `finding`, or missing.** The stream is read whole before joining; a finding whose record is
  missing still gives an advisory, with an empty summary.
- **One module, two OSV ids, one at symbol level and one at module level.** Both advisories carry `level:
  symbol`.
- **A standard-library finding with no `fixed_version`.** Needs Plan, "Go toolchain advisory; ... (v1.26.4 -> no
  fixed version)".
- **A Go advisory merged with a Dependabot alert for the same module.** `current` from govulncheck, the highest
  `fixed` of the two, both ids, `meta` from govulncheck.
- **npm, several installed copies of one package.** `current` is the lowest; the fix that clears it clears the
  others.
- **npm, `package-lock.json` missing, version 1, or unreadable.** `current` is `""`; a range with one
  alternative still yields its fix; the advisory lands on "current version unknown; fixed in X" as today.
- **npm, a `fixNote` advisory merged with a Dependabot alert that names a patch.** `fixed` is no longer empty, so
  rule 3 does not apply and the note is not used.
- **pip-audit, an entry `release_key` cannot read** (for example a commit hash): ignored when choosing.
- **gh prints an error object and exits 0.** Controller ruling (agent, unconfirmed): a decoded value that is not a list, or an element that is not an object, raises ValueError (Task 6 review).

## Tests (each fails before its fix)

Fixtures are recorded tool output, trimmed to the records a test needs; the plan gives the source of each.

- **Part A** (`tests/test_bump_categorize.py`, `tests/test_bump_contracts.py`): `Advisory.meta` defaults to `{}`
  and survives `dump` and `load_advisories`; a payload without `meta` loads; `_merge` keeps the first value of a
  key; `needsPlan` routes ahead of "no fixed version" and of a patch-level fix, with the versions in the reason;
  `fixNote` replaces the no-fix reason and is ignored when `fixed` is set; every row of the rule 5 table.
- **Part B** (`tests/test_bump_eco_go.py`): the catalog-only recording gives `[]` and an empty plan; the gin
  recording gives exactly four `(module, id)` advisories with their `current` and `fixed`, GO-2022-0493 under
  `golang.org/x/sys`, and `categorize` puts gin (`v1.6.3` to `v1.9.1`, minor) and `x/sys` in security fixes with
  no "no fixed version" item; the no-fix recording gives one advisory for `gopkg.in/square/go-jose.v2` with
  `fixed == ""`, in Needs Plan as "security advisory with no fixed version"; the standard-library recording
  gives `stdlib`, `v1.26.4`, merged fix `v1.26.6`, in Needs Plan with "toolchain" in the reason and nothing in
  security fixes; GO-2022-0493 alone is Needs Plan "cannot order", not Skipped; levels (`symbol` for gin,
  `package` for `x/sys` in the recording); a finding without a module raises (none of the 437 recorded findings lacks a module, a version or an id).
- **Part C**: the recorded database-unreachable stdout with exit 1 raises, the message carries the exit code
  and the stderr tail, and a credential in a URL is masked; exit 1 with findings returns them; `bump.main`
  returns 1 and prints an `error` object on stderr.
- **Part D** (`tests/test_bump_eco_python.py`): the `pick_fix` table (same line; no same-line fix; all below;
  unreadable entries; unreadable current; empty list); on the recording, `django` PYSEC-2022-304 alone is a
  patch-level security fix to `4.1.2`, not Skipped.
- **Part E** (`tests/test_bump_eco_node.py`): the table above, for both recordings; `lodash` with no update
  record is Needs Plan with the `fixNote` reason, not "security advisory with no fixed version"; no advisory has
  `fixed == "4.22.3"` (the version of `express` that npm would install); `range_fix` table (`<X`, `>=A <X`, `>=A <=X`, two
  alternatives with and without `current`, a hyphen range, an empty range); `lock_versions` on a version 3 lock,
  a version 1 lock and garbage; the verb passes the lockfile for npm and not for pnpm.
- **Part F** (`tests/test_bump_codehost_github.py`): the exact argv; two concatenated arrays give the advisories
  of both; one array still works.

## Documents

- `dependencies/skills/bump/reference/contracts.md`: the Advisory table (`:61-75`) gains `meta` and its four
  keys; `fixed` says what "empty" means per source; the `audit` row (`:188`) says Go reports govulncheck findings
  only, with `current`, `fixed` and `level`, and that a failed govulncheck exits 1; the `alerts` row (`:205`)
  says every open alert is read.
- `dependencies/skills/bump/reference/adding-adapters.md`: the `alerts` example (`:293-298`) uses the paginated
  call; the guidance at `:115-118` says an audit adapter reports the tool's verdict on this build, sets `current`
  and `fixed` from it, and raises when the tool failed without a result.
- `dependencies/skills/bump/SKILL.md`: `:190-191` (the Needs Plan reasons: toolchain, fix note, cannot order);
  one sentence that a Go advisory carries `advisory.meta.level` and an npm one may carry `advisory.meta.fixVia`,
  both named in the plan; Error Handling `:446` and `:449` (a failed Go audit is exit 1, not an empty result)
  and one bullet after `:450`.
- `tests/test_bump_contracts.py:78-120` already reads these three files; the prose assertions go there.
- No derived artifact changes: no skill or plugin is added, removed or renamed, and no file another plugin reads
  changes shape. `docs/ARCHITECTURE.md` is not affected.

## Where the rulings meet the evidence

0. **Rulings 1 to 3 do not reach an advisory whose update record reads `none`.** `categorize.py:155-159` sends
   a record with bump `none` to Skipped as "up to date" with the advisory attached; `_place_advisory` never sees
   it. For Go that record exists whenever a module moves from one pseudo-version to another (six such records in
   the affected project). Measured on the prototype with the recorded finding GO-2022-0493 and an update record
   `golang.org/x/sys v0.0.0-20200116... -> v0.0.0-20220412...`: the item lands in Skipped, reason "up to date".
   Today that cannot hide a Go vulnerability only because every Go advisory is noise; after Part B it can. The
   non-goal "no change to how an advisory attached to an update record is bucketed" is what leaves it open. See
   open point 1, which is ruled into #166 as ruling 7.
1. **Ruling 4, npm: the fixed version is not in `via` or `range`.** Those hold vulnerable ranges. An exact fix
   follows only when the range's upper bound is `<X` (six of eight packages in the recording, each equal to
   pnpm's `patched_versions`). For `<=X` (`lodash`, `qs`) the output says only "above X". The design gives those
   a truthful Needs Plan reason through `fixNote` instead of a version, so `fixAvailable: true` no longer reads
   as "no fix", but a transitive `qs` is still not applied automatically on npm. Getting the exact version needs
   a registry lookup (`npm view <name> versions --json`, lowest version above `X`). See open point 2.
2. **Ruling 4, npm: an entry with no advisory of its own** is not covered by the ruling. The design emits it
   only when npm's fix is an upgrade of that same package (agent call).
3. **Ruling 4, Python: "if none, the highest"** was not observed (0 of 27). If it occurs, the result is fixed
   below current, which `categorize` would skip as "already fixed" while pip-audit says the package is
   vulnerable. Ruling 8 routes that case to Needs Plan through `meta["fixNote"]`.
4. **Ruling 4, Go exit status** holds: every successful `-json` scan recorded exited 0, with or without
   findings.
5. **Ruling 2, level in the reason text**: not done; it is in `meta` and in the skill's plan instructions.
6. **Ruling 1, `toolchain`** is routed like `stdlib` by analogy. The module name is in the database index; no
   finding for it was recorded.
7. **Ruling 3 covers advisories only.** The same reading of two pseudo-versions as equal also marks six real
   pseudo-version updates of the affected project "up to date" (`categorize.py:155`, through `classify_bump`).
   That is the update path, not advisory parsing; it is listed as a follow-up.
8. **Scanner version.** The run used govulncheck v1.10.0; the recordings are v1.9.0, because a v1.10.0 binary
   built for the investigation could not reach the database from that machine. Both report `protocol_version
   v1.0.0`, and the reproduction matches the run's counts exactly.

## Agent calls for Eric to confirm

1. Controller rulings 1 to 11 above (made by an agent, not by Eric).
2. `meta["fixNote"]` and `meta["fixVia"]` as contract keys; the reason texts in Parts A, B and E.
3. A govulncheck finding that cannot be attributed to a module is an error.
4. The level is not in any reason text; `meta["level"]` is the module's highest level.
5. The error tail masks URL credentials.
6. npm: an entry with no advisory of its own is emitted only when its own upgrade is the fix; `current` is the
   lowest installed copy; `fixed` prefers the bound derived from the package's own advisories over
   `fixAvailable.version`.
7. `pick_fix` with an unreadable current takes the highest fix.
8. `parse_alerts` accepts concatenated arrays.

## Open points for Eric

1. **An advisory on a record that reads `none` is Skipped as "up to date"** (point 0 above). Not in the plan,
   because it changes the update-record path that the rulings left alone. Recommendation: rule it into Task 1.
   The change: at `categorize.py:155`, a record with bump `none` that is not a replace target and has an advisory
   is not skipped and not marked as recorded, so its advisory goes through `_place_advisory` like one with no
   record (no fix, cannot order, already fixed, or a fix to apply). A record with no advisory, and a replace
   target, behave as today. Test: the recorded GO-2022-0493 with that pseudo-version record is Needs Plan "cannot
   order", not Skipped; a record `1.2.3 -> 1.2.3` with an advisory fixed in `1.2.3` is still Skipped.
2. **npm exact fix for `<=X` ranges.** Recommendation: land the note now; decide the registry lookup separately
   (it adds a network call per package and a version-ordering rule for pre-releases).
3. **Python, every listed fix below the installed version.** Ruled into #166 as ruling 8: it routes to Needs
   Plan, built and unit-tested on a constructed audit document because there is no recording of it.
4. **Recordings with govulncheck v1.10.0.** Recommendation: re-record the four Go fixtures on a machine where
   v1.10.0 reaches the database, and compare.

## Follow-up issues for the controller to file

1. `pnpm audit --json` exiting 1 with empty stdout is read as no advisories (`node.py:484-485`). Seen locally
   with pnpm 9.15.9 on the affected project ("packages field missing or empty"); not confirmed for the CI run.
2. The CI bump step of the affected project runs without `GH_TOKEN`, so `codeHost alerts` most likely returned
   `[]` there (`github.py:172-173`). That repository's workflow, not this one.
3. `classify_bump` reads two pseudo-versions (and a release against its pre-release) as equal, so a real update
   is skipped as "up to date" (`categorize.py:155`). Six on the affected project.
4. An advisory on a package whose update record is `none` goes to Skipped as "up to date" with the advisory
   attached (`categorize.py:155-159`), including an advisory with no fix. Only if open point 1 is not ruled into
   #166.
5. `npm audit` and the non-uv `pip-audit` path ignore the exit status (`node.py:484`, `python.py:419`); a failed
   `gh api` returns `[]` (`github.py:172-173`).
6. npm: registry lookup for the exact fix (open point 2).

## Landing

One branch, `fix/166-advisory-parsing`, cut from `main` at `c2d637e`. Seven tasks in order; Part A first because
Parts B and E set `meta`. The last task is the documents and carries `Closes #166`. The controller runs the five
exit checks, fast-forwards `main` and pushes.

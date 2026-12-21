# Backlog bugs, tests and minor follow-ups (2026-12-07) — design

Date: 2026-12-07. Issues: #170, #168, #177, #178, #173, #174, #175, #176, #169, #163, #165, #172, #167, #179,
#180, #181, #182, #164, #184, #183, #125. Plan: `docs/superpowers/plans/2026-12-07-backlog-bugs.md`. All line
numbers are at `main` commit `5758fd1`; the issues' own line numbers are stale.

## Intent

Twenty-one open issues, none of them a feature: bugs that make a failed check read as a clean one, a categorizer
that mislabels or hides advisories, apply and commit steps that can lose or misreport work, one hole in the
`.local/` rule, three fuzzing leftovers, and the minor findings earlier reviews deferred. They land in seven
batches, one branch each. Features #171 and #66 are out of scope.

## Human decisions (Eric Fitzgerald, 2026-12-07)

Each is labeled "Human decision" where it is applied below. The source is the run ledger,
`.superpowers/sdd/2026-12-07-backlog-bugs/progress.md`.

1. **Human decision 1: landing.** Per batch: merge to `main` locally and push `main` once all five exit checks
   pass (standing approval). No pull requests, no version bumps.
2. **Human decision 2 (#164): in scope.** An `fcntl.flock` liveness lock held by the running CATS process; the
   sweep removes the headers of any run whose lock it can take (covers SIGKILL).
3. **Human decision 3 (#174, #176).** #174: the plain update still auto-applies as a normal bump (not labeled a
   security fix); the no-fix advisory goes to Needs Plan with "no fixed version". #176: a finding on a replaced
   module goes to Needs Plan with a "replaced module" note; `SKILL.md` is updated.
4. **Human decision 4 (#181).** Readers use `mode=ro&immutable=1` only when the run is known finished (no
   `.running` marker and `results.finished` true); else plain `mode=ro`.
5. **Human decision 5 (#179, #180).** Fall back to the main checkout only for a real linked worktree (`--git-dir`
   differs from `--git-common-dir` and the common dir's basename is `.git`); otherwise `<toplevel>/.local`; with
   no work tree (cwd in `.git/` or a bare repository) refuse with an actionable error; the snippet and the
   resolver agree.
   **Human decision 5a (given after the first draft of this design, same day).** Keep the bare-repository
   fallback: a linked worktree also falls back when its common dir is itself a bare repository
   (`core.bare=true`); the main `.local` is `<common dir parent>/.local`, exactly as #161 pinned. Submodules and
   `--separate-git-dir` still never fall back. The refusal with no work tree is unchanged.
6. **Human decision 6 (#165).** Reset only the failing unit's `filesModified`; the Phase 8 guard keys on
   `filesModified`; one commit per run.
7. **Human decision 7 (#167, plugin root).** Prefix `${CLAUDE_PLUGIN_ROOT}` on every bundled path the agent runs
   or reads at runtime; leave passing prose mentions; add a structure test pinning the rule.
8. **Human decision 8.** The earlier unconfirmed rulings of #158 to #161 are all confirmed. A manifest with
   `layout: true` or `1.0` stays foreign and is never pruned; that #184 bullet is closed with a pinning test and
   a docstring note.

Everything else in this document is a call by the design agent. Each is marked **agent call, unconfirmed** and
listed again under "Agent calls, unconfirmed".

## Non-goals

- No feature work (#171, #66), no version bump, no pull request, no history rewrite.
- No change to the resolver's retention numbers (five runs, 24 hours) or to the audit verbs' stdout shape (a list
  of advisories).
- #125's upstream-tracking bullet is not implemented: a comment only.
- `~/Scripts/provision-repo-config.py` is outside this repository and is not changed.

## Status at HEAD

Every defect was looked for at `5758fd1`. None is already fixed; one bullet of #184 is half pinned.

| Issue | Still present | Where at HEAD |
|---|---|---|
| #170 | yes | `node.py:588-596` with `parse_audit` `node.py:150` (`json_text or "{}"`); `python.py:449-450` with `parse_audit` `python.py:247`; `codehosts/github.py:192-195` |
| #168 | yes (same hole as #170, pnpm) | `node.py:150`: empty stdout parses as `{}` and gives `[]` |
| #177 | yes | `python.py:312-313` (`uv export` failure returns `[]`); `python.py:354-361` (`_parse_audit_lenient`) |
| #178 | yes | `go.py:446-448`: a non-zero exit with findings returns them, stderr dropped |
| #173 | yes | `go.py:215-218`: `parse_list_stream` breaks at the first undecodable value |
| #174 | yes | `categorize.py:195-197` |
| #175 | yes | `categorize.py:77-100` (`_merge`, highest `fixed` at line 94) |
| #176 | yes | `categorize.py:173`, `180-183`; `SKILL.md:171`, `:465` |
| #169 | yes | `categorize.py:38-41`, reached from `categorize.py:180-183` |
| #163 | yes | `go.py:449-467`: no vendor step, `vendor/` never in `filesModified` |
| #165 | yes | `dependencies/skills/bump/SKILL.md:261`, `:270`, `:275`, `:282` (`git checkout -- .`); `:297` (guard keys on "applied") |
| #172 | yes; **govulncheck v1.10.0 reaches the database from this machine** (see Evidence) | four fixtures say `"scanner_version": "v1.9.0"` |
| #167 | yes, all thirteen bullets | per bullet below |
| #179 | yes | `scripts/runfiles.py:676-689`; `environment/scripts/env_check.py:360-382`; `issues/scripts/refresh_gh_projects.py:104-119`; `session/scripts/repo-state.sh:271-276`; the snippet in five `SKILL.md` files |
| #180 | yes | `tests/test_local_dir_rule.py:155-163` (seven cases); `:318` (two phrasings) |
| #181 | yes | `catslib/results.py:230`, `catslib/report.py:37`, `cats_tool.py:163`, `catslib/classify.py:156` |
| #182 | yes | `catslib/runner.py:713-727` |
| #164 | yes | `catslib/runner.py:912-945` (24-hour rule only) |
| #184 | yes; bullet 5 is pinned for `True` on the prune side (`tests/test_runfiles_lifecycle.py:1432-1438`), not for `1.0`, and no docstring says it | `scripts/runfiles.py:542-556`, `:646-663`, `:1136-1161`, `:1114-1115`; `scripts/gen_runfiles.py:32-46` |
| #183 | yes, all six bullets | `tests/runfiles_structure.py:86-106`; `tests/test_runfiles_pipeline.py:836-911`; `tests/test_runfiles_structure.py:323-348` |
| #125 | yes, all nine bullets | `session/scripts/idle-handoff.sh:128-146`, `:245`, `:308-325`, `:335-356`, `:579`, `:626`; `tests/test_session_scripts.py:878-900`, `:937-946` |

## Evidence gathered for this design

Experiments ran in scratch directories on 2026-12-07 (git 2.56.1, go 1.27.4, govulncheck v1.9.0 installed and
v1.10.0 built for the test, npm 11.19.1, pnpm 12.21.0, uv 0.11.32, pip-audit 2.10.1 through `uv tool run`, gh
2.106.1, SQLite 3.47.1). Results are quoted where they decide something.

- **govulncheck v1.10.0 (#172).** `GOBIN=<scratch>/bin go install golang.org/x/vuln/cmd/govulncheck@v1.10.0`
  built. `govulncheck -version` printed `Scanner: govulncheck@v1.10.0`, `DB: https://vuln.go.dev`, `DB updated:
  2026-12-04 21:12:45 +0000 UTC`. A scan of a module requiring `gopkg.in/square/go-jose.v2 v2.6.0` exited 0
  with 224 `osv` messages and 3 `finding` messages (GO-2024-2631 at module, package and symbol level, each
  without a `fixed_version`). The #166 scratch (`.superpowers/sdd/2026-12-06-issue-166/i166/`: `ginmod`,
  `nofixmod`, `tmi-clone`, `make_fixtures.py`) is still on this machine. #172 is therefore a real task.
- **npm audit failures.** With `package.json` and no lockfile, `npm audit --json` exits 1 and prints
  `{"error": {"code": "ENOLOCK", "summary": "This command requires an existing lockfile.", ...}}` on stdout.
  With a lockfile and an unreachable registry it exits 1 and prints `{"message": "request to ... failed, reason:
  connect ECONNREFUSED 127.0.0.1:9", "error": {"summary": "", "detail": ""}}`. A successful audit with
  findings also exits 1; its keys are `auditReportVersion`, `metadata`, `vulnerabilities`. Neither failure has a
  `vulnerabilities` key, so `parse_audit` returns `[]` for both today.
- **pnpm audit failures.** No lockfile: exit 1, **empty stdout**, stderr `Error: ERR_PNPM_AUDIT_NO_LOCKFILE`.
  Unreachable registry: exit 1, empty stdout, stderr `Error: ERR_PNPM_AUDIT_BAD_RESPONSE`. A project with no
  dependencies: exit 0 and `{"advisories": {}, "metadata": {...}}`. A successful audit with findings exits 1
  with keys `advisories`, `metadata`. So the exit status cannot tell a failure from findings; the shape can.
  #168 reported "packages field missing or empty" with pnpm 9.15.9, which is not installed here; the rule below
  does not depend on the message.
- **pip-audit failures.** `pip-audit --locked <dir without a lockfile> --format json` and `pip-audit -r
  <missing file> --format json` both exit 1 with **empty stdout** and `ERROR:pip_audit._cli:...` on stderr. A
  successful audit with findings also exits 1, with `{"dependencies": [...], ...}` on stdout.
- **`uv export --frozen`.** Without `uv.lock`: exit 2, `error: Unable to find lockfile at uv.lock, but --frozen
  was provided`. With a **stale** lock (a dependency added to `pyproject.toml` after locking) it exits 0 and
  exports the stale lock; only `uv lock --check` reports staleness. The comment at `python.py:313` ("or stale
  under --frozen") is wrong: a stale lock is not a failure mode of the audit path.
- **`gh api` failures.** `gh api --paginate repos/<owner>/<repo>/dependabot/alerts?...` on a repository the
  token may not read alerts for: exit 1, stdout `{"message":"You are not authorized to perform this
  operation.",...,"status":"403"}`, stderr `gh: You are not authorized to perform this operation. (HTTP 403)`.
  On a missing repository: exit 1, `"status":"404"`, stderr `gh: Not Found (HTTP 404)`.
- **Vendored Go module (#163).** After `go get golang.org/x/text@v0.14.0` and `go mod tidy` in a module with
  `vendor/`, `go build ./...` exits 1 with `go: inconsistent vendoring`; `go mod vendor` exits 0 and the build
  passes; `git status --porcelain -- vendor` then lists `vendor/modules.txt`. In a workspace `go mod vendor`
  exits 1 (`'go mod vendor' cannot be run in workspace mode. Run 'go work vendor'`); `go work vendor` exits 0.
- **git answers by repository shape (#179, #180).** `--git-dir` and `--git-common-dir` asked with
  `--path-format=absolute`; both are spelled the same way (symlinks resolved) when reached through a symlink.

  | cwd | `--show-toplevel` | `--git-dir` | `--git-common-dir` | `--is-inside-work-tree` |
  |---|---|---|---|---|
  | main checkout, or a subdirectory | `main` | `main/.git` | `main/.git` | `true` |
  | linked worktree | `wt` | `main/.git/worktrees/wt` | `main/.git` | `true` |
  | submodule `super/s` | `super/s` | `super/.git/modules/s` | `super/.git/modules/s` | `true` |
  | linked worktree of that submodule | `sub-wt` | `super/.git/modules/s/worktrees/sub-wt` | `super/.git/modules/s` | `true` |
  | `--separate-git-dir` checkout | `sep` | `sepgit/store` | `sepgit/store` | `true` |
  | linked worktree of it | `sep-wt` | `sepgit/store/worktrees/sep-wt` | `sepgit/store` | `true` |
  | worktree of a bare `bare/repo.git` | `bare-wt` | `bare/repo.git/worktrees/bare-wt` | `bare/repo.git` | `true` |
  | worktree of a bare `dotbare/.git` | `dotbare-wt` | `dotbare/.git/worktrees/dotbare-wt` | `dotbare/.git` | `true` |
  | `main/.git`, `main/.git/objects` | exit 128 | `main/.git` | `main/.git` | `false` |
  | bare `bare/repo.git`; `dotbare` | exit 128 | the bare directory | the same | `false` |
  | `super/.git/modules/s` | `super/s` (exit 0) | `super/.git/modules/s` | the same | `false` |
  | no repository | exit 128 | exit 128 | exit 128 | exit 128 |

  Today's rule takes the parent of the common dir whenever the top level has no `.local/`: `super/.git/modules`
  for the submodule and `sepgit` for the separate git dir, neither of which is a checkout.

  Telling a bare common dir from a linked worktree (Human decision 5a): `git rev-parse --is-bare-repository`
  prints `false` in every linked worktree, a bare repository's included. `git --git-dir=<common dir> rev-parse
  --is-bare-repository` prints `true` for `bare/repo.git` and `dotbare/.git` and `false` for `main/.git`,
  `super/.git/modules/s` and `sepgit/store`. `git config --get core.bare` from the worktree agrees, except that
  it prints nothing (exit 1) for a bare repository that keeps `core.bare` in `config.worktree`
  (`extensions.worktreeConfig`), where the `--git-dir` form still prints `true`.
- **SQLite read-only opens (#181).** On a cleanly closed WAL database (only `t.db` on disk), a `mode=ro` open
  creates `t.db-wal` and `t.db-shm` and leaves them after it closes; a `mode=ro&immutable=1` open creates
  nothing. With a writer holding committed rows in a 4152-byte WAL, the immutable reader returned the old row
  and the plain reader the new one: an immutable open is only right when no WAL content exists.
- **The Codex wake turn (#125).** Recorded on 2026-11-30
  (`docs/superpowers/specs/2026-11-29-idle-handoff-design.md:324`): "The queued turn fires UserPromptSubmit with
  `prompt` equal to the queued text".
- **Plugin-root paths (#167).** Twenty-nine `SKILL.md` mentions name a file that exists under the plugin root
  (`scripts/...` or `references/...`) without `${CLAUDE_PLUGIN_ROOT}`: 13 in `discover`, 9 in `localization`, 2
  each in `environment`, `session` and `test-integration`, 1 in `issues`. `dependencies/skills/bump/SKILL.md`
  names `reference/contracts.md`, which lives beside the skill, not under the plugin root, and is not counted.

---

## Batch 1: a failed audit never reads as clean (#178, #173, #170, #168, #177)

### The rule

An audit or alerts verb has three outcomes, and only the first two exist today for govulncheck (#166):

| Outcome | What the verb does |
|---|---|
| The tool ran and its output is the documented shape | return the advisories, possibly `[]` |
| The tool's output is not that shape: empty, not JSON, an error object, a failed export, a failed `gh api` | raise `RuntimeError`; `bump.py` exits 1 with `{"error": ...}` on stderr (`bump.py:41-45`) |
| The tool reported findings and also failed in part (#178) | return the findings and print one `warning: ` line on stderr |

The exit status alone decides nothing for npm, pnpm and pip-audit, because all three exit 1 when they find
something (Evidence). The shape decides; the exit status and the error text go in the message.

### Shared helper (agent call, unconfirmed)

A new module `dependencies/scripts/bumplib/failures.py` holds two functions:

- `error_tail(result, *, stdout_fallback=True) -> str`: `go.py:304-310` moved verbatim (last 300 characters of
  stderr, or of stdout when stderr is empty and `stdout_fallback` is true; URL credentials and token-like query
  values masked). `go.py` imports it as `_error_tail`, so `tests/test_bump_eco_go.py:615-634` keep passing.
- `warn(text: str) -> None`: prints `warning: <text>` to stderr. `python.py:345-349` (`_outdated_uv`) already
  prints a line of this form and moves to `warn`.

### #178 govulncheck: a non-zero exit with findings is reported

`go.py:446-448` becomes: with `out.returncode != 0` and findings, call
`warn(f"govulncheck exited {rc} after reporting {n} finding(s); the scan may be incomplete: {tail}")` and return
the findings. `tail` is `error_tail(out, stdout_fallback=False) or "no error text"`: the stdout of a scan with
findings is the JSON stream, never an error text. The stdout contract (a list) does not change (agent call,
unconfirmed: the issue offers "a warning in the bump output").

Test (fails before): `TestGoAuditFailure`, exit 1, stdout `govulncheck_findings_gin.json`, a stderr text. Four
advisories are returned and stderr holds one line starting `warning: govulncheck exited 1 after reporting 4
finding(s)` with the stderr text, its URL credential masked. The stderr text is written by hand: no real partial
failure with findings could be produced, and #178 does not ask for a recording.

### #173 `go list`: an undecodable stream is rejected

`parse_list_stream` (`go.py:203-228`) reads its objects through `_json_stream` (`go.py:122-136`), which gains a
label argument for its message, so content that cannot be decoded raises `ValueError` instead of `break`.

Its one caller, `_declared_paths` (`go.py:249-264`), feeds rename detection, whose contract is "any lookup
failure leaves the record unchanged" (`go.py:276`). It catches the `ValueError`, calls
`warn("go list output is unusable (<error>); rename detection skipped for <n> module(s)")` and returns `{}`
(agent call, unconfirmed). Nothing of a cut stream is used. The alternative, failing the whole `outdated` verb,
would stop every Go update because an auxiliary probe was cut short; an undetected rename is still caught at
apply time (`SKILL.md:261`, the `renamed` result).

Test (fails before): the recorded `tests/fixtures/bump/go_list_json_stream.txt` cut in the middle of its second
object: `parse_list_stream` raises `ValueError` naming the offset (today it returns the first record);
`_declared_paths` with that stdout returns `{}` and stderr holds the warning.

### #170 and #168 Node: `npm audit` and `pnpm audit`

`parse_audit` (`node.py:149-234`) raises `ValueError` when the text is empty or whitespace, is not a JSON object,
or has neither an `advisories` object nor a `vulnerabilities` object. When the object carries `error` or
`message` (npm's two failure shapes), the message names `error.code`, `error.summary` and `message`, whichever
are non-empty strings. `handle("audit")` (`node.py:585-596`) wraps it:
`RuntimeError(f"{mgr} audit failed ({e}); exited {rc}: {error_tail(out)}")`. A pnpm project with no dependencies
(`{"advisories": {}}`, exit 0) stays a clean `[]`.

Tests (fail before; fixtures are the recordings named in Evidence, made again by the plan's commands):

- `npm_audit_fail_enolock.json` as stdout, exit 1: `RuntimeError` containing `npm audit failed` and `ENOLOCK`.
- `npm_audit_fail_endpoint.json` as stdout, exit 1: `RuntimeError` containing `ECONNREFUSED`.
- pnpm, stdout `""`, stderr `pnpm_audit_fail_no_lockfile.stderr.txt`, exit 1: `RuntimeError` containing
  `pnpm audit failed` and `ERR_PNPM_AUDIT_NO_LOCKFILE` (#168).
- stdout `""` with exit 0 is an error too; `pnpm_audit_empty_project.json` (exit 0) gives `[]`.

### #170 and #177 Python: `pip-audit` on both paths

`parse_audit` (`python.py:245-273`) raises `ValueError` unless the text is a JSON object holding a
`dependencies` list. `_parse_audit_lenient` (`python.py:354-361`) is deleted. A new
`_audited(result, what) -> list` turns that `ValueError` into
`RuntimeError(f"{what} failed (exit {rc}): {error_tail(result)}")`.

- Non-uv path (`python.py:449-450`): `_audited(out, "pip-audit")`.
- uv path (`python.py:276-331`): a non-zero `uv export` is a failure of that project
  (`uv export failed in <project> (exit N): <tail>`), and so is unusable pip-audit output
  (`pip-audit failed in <project> ...`). Every project is audited; then, if any failed, one `RuntimeError` names
  every failed project and its reason (agent call, unconfirmed: any failed project fails the verb. Returning
  the healthy projects' advisories beside a warning was the alternative; it leaves stdout `[]` when the healthy
  projects are clean, which is the defect again).
- The comment at `python.py:313` goes; a stale lock is audited as it stands (Evidence).

Tests (fail before): uv, `uv export` exit 2 with the recorded stderr `uv_export_fail_no_lockfile.stderr.txt`:
`RuntimeError` containing `uv export failed in .` and `Unable to find lockfile`. uv, pip-audit exit 1, stdout
`""`, recorded stderr `pip_audit_fail_no_lockfiles.stderr.txt`: `RuntimeError`. Two projects, one failing: the
error names only the failing one and both were audited. Non-uv, exit 1, stdout `""`, recorded stderr
`pip_audit_fail_invalid_requirements.stderr.txt`: `RuntimeError` containing `pip-audit failed`. The existing
test at `tests/test_bump_eco_python.py:620` ("a usage banner must not crash the run") pins the old leniency
and is reversed: a banner is a `RuntimeError`.

### #170 GitHub: `gh api`

`codehosts/github.py:193-194` becomes
`raise RuntimeError(f"gh api dependabot alerts failed (exit {rc}): {error_tail(r)}")`. A missing `gh` still
gives `[]` (the documented degradation for a tool that is not installed). No status is special-cased: "alerts
are disabled" and "not authorized" both mean the alerts are unknown, and the skill already reports an unknown
source without blocking updates (`SKILL.md:449`).

Tests (fail before): the recorded `gh_alerts_fail_403.json` and `gh_alerts_fail_404.json` as stdout with their
recorded stderr lines, exit 1: `RuntimeError` containing `HTTP 403` or `HTTP 404`.

### Documents

- `dependencies/skills/bump/SKILL.md:449`: the list of what exits 1 gains the new cases; the caveat sentence
  ("some failures still return empty ...") is removed, because no failure returns empty any more. One new
  Error Handling bullet: a `warning: ` line on stderr from any verb is copied into the final report beside its
  source and never read as success.
- `dependencies/skills/bump/reference/contracts.md:189` (audit row: no "audits as `[]`" for a project without a
  lock; the failure cases; the govulncheck warning), `:206` (alerts row: a failed `gh api` is an error), `:254`
  (missing tool versus failed tool).
- A prose test in `tests/test_bump_contracts.py` pins both documents.

### Edge cases

- A second run repeats the failure and the same message; nothing is stateful.
- `gh api --paginate` that fails on a later page exits non-zero with earlier pages on stdout: an error, the
  alerts are unknown.
- A tool that is not installed is unchanged: `[]`.

---

## Batch 2: the categorizer (#174, #175, #176, #169)

All four change `dependencies/scripts/bumplib/categorize.py`, so they run in this order on one branch.

### #174 an advisory with no fix does not turn an update into a security fix (Human decision 3)

A merged advisory is **plan-only** when its `fixed` is empty or its `meta.needsPlan` is a non-empty string. In
the record loop (`categorize.py:168-199`) a record never consumes a plan-only advisory:

- the record is bucketed as if it had no advisory: `safe` with `"<bump> update"`, or Needs Plan with
  `Major (<current> -> <latest>)`, an exclusion or a rename, each with `advisory: None`;
- the advisory is placed by `_place_advisory` (`categorize.py:109-148`), with the record's `current` when its
  own is empty. That gives Needs Plan with `security advisory with no fixed version`, the `fixNote`, or
  `<needsPlan note> (<current> -> <fixed or "no fixed version">)`.

Human decision 3 covers the no-fix case. Treating a `meta.needsPlan` advisory the same way on this path is an
agent call, unconfirmed (the issue notes that neither key is read here). One package can now appear twice in a
plan: its update in `safe` and its advisory in Needs Plan.

Test (fails before; the issue's probe): the advisory parsed from the recorded
`govulncheck_finding_no_fix.json` (GO-2024-2631, `gopkg.in/square/go-jose.v2`, `v2.6.0`, `fixed == ""`) with a
record `v2.6.0 -> v2.6.3`: `securityFixes == []`, one `safe` item `patch update` with `advisory is None`, one
Needs Plan item with reason `security advisory with no fixed version` and `ids == ["GO-2024-2631"]`. Today the
item is in `securityFixes` as `security fix (GO-2024-2631)`.

### #175 `_merge` no longer hides a no-fix advisory

`_merge` (`categorize.py:77-100`) splits one package's advisories by whether `fixed` is set and merges each part
on its own, with today's rules. The part with a fix drops `meta.fixNote` (the note only describes an empty
`fixed`); the part without one keeps it. `merged` holds up to three advisories per key: the plain fixed one first, then the `needsPlan` one with a fix, then the one with no fix.
A record consumes only the plain fixed one; the others are always placed by `_place_advisory`.
Agent call (not a human decision): every part takes the group's first known `current`, so a part whose own advisories lack one still shows it. Agent call (branch review of batch 2): `_merge` splits three ways (not plan-only, plan-only with a fix, no fix). A `meta.needsPlan` advisory never hides a plain fix, and a no-fix advisory never merges into a `needsPlan` advisory that has a fix (the Go stdlib pair).

Tests (fail before):

- Two recorded advisories of `golang.org/x/sys` from `govulncheck_findings_gin.json`, one with its `fixed`
  blanked by `dataclasses.replace` (no recording holds a fixed and an unfixed id on one module): the security
  fix names only the id that has a fix; the other id is a Needs Plan item `security advisory with no fixed
  version`. Today one item names the unfixed id.
- A pip-audit advisory with `fixed == ""` and a `fixNote` (current `4.1.0`) beside a Dependabot alert with
  `fixed == "3.2.16"`: Needs Plan holds the pip-audit advisory with its `fixNote` as the reason, and Skipped
  holds `advisory already fixed (4.1.0 >= 3.2.16)` for the alert alone. Today the pair is one Skipped item.
- A `fixNote` never sits beside a non-empty `fixed` in any item.

`contracts.md:76` (the last sentence, on merging) is updated.

### #176 a finding on a replaced module goes to Needs Plan (Human decision 3)

`_place_advisory` takes `replace_targets` and gains a branch after "not covered":
`replaced module: a replace directive overrides <package>; advisory not applied (<current or "unknown"> ->
<fixed or "no fixed version">)`. In the record loop a replace target's record is Skipped as `replace directive`
with `advisory: None` and never consumes an advisory, so the advisory always reaches that branch, with or
without a record. Before this, a record-less advisory on a replaced module was a `transitive security fix` that
`go get` cannot land (`SKILL.md:266`).

Tests (fail before): a replaced module with a `minor` record and a recorded advisory: the record is Skipped
without an advisory, Needs Plan holds the advisory with `replaced module` in its reason, `securityFixes` is
empty. The same advisory with no record: Needs Plan with the same note.

`SKILL.md:171` and `:465` change from "never updated or reported" to: never updated; an advisory on one is
reported in Needs Plan as a replaced module. A prose test pins both lines.

### #169 `classify_bump` orders two versions with the same release

`classify_bump` (`categorize.py:38-46`) keeps its triple comparison. When the triples are equal and the strings
differ, it compares what follows the triple (agent call, unconfirmed):

| Tail after `MAJOR.MINOR.PATCH` | Reads as |
|---|---|
| starts with `-` (semver, Go pseudo-versions, npm) | a pre-release; identifiers split on `.`, numbers below text, numbers compared as numbers; build metadata after `+` ignored |
| a PEP 440 marker: optional `.`, `-` or `_`, then `dev`, `a`, `alpha`, `b`, `beta`, `c`, `rc`, `pre` or `preview`, not followed by another letter, then an optional number | a pre-release ranked `dev < a < b < rc`, then by its number |
| anything else (empty, `+build`, `.post1`, a fourth component) | the release |

A pre-release is below its release; two pre-releases compare by key. When `latest` is newer only by its tail the
bump is `patch`, the smallest class that is not `none`. Two releases that differ only in a tail read as the
release stay `none`, as today (`1.0.0` against `1.0.0.post1`, and four-component versions): listed in the
closing comment.

`_place_advisory` keeps Controller ruling 7 of #166 for an advisory with no record: its "cannot order" branch
(`categorize.py:138-139`) tests `_unordered` before it reads `bump`, so that outcome does not move (agent call,
unconfirmed). A record whose bump was `none` only because of the tie is now `patch`, and an advisory on it
follows the record as a `security fix`, like any other record.

**Superseded (Eric's decision, 2026-12-19, #186):** this agent call is replaced by a human decision. When
`_version_key` orders the current version below the fix, `_place_advisory` places the advisory as a security fix
(or already fixed, when the current is at or above it). "cannot order" stays only for two different strings that
`_version_key` ranks equal (`1.0` and `1.0.0`), and such an item carries bump `none`. Two follow-ups travel with
it (#186): a record whose `latest` is below the advisory's `fixed` is a plain update and the advisory is placed
on its own (the same route as a plan-only advisory), and `replaceTargets` entries are `{project, name}` pairs.

Tests (fail before): `classify_bump("v0.0.0-20200116001909-b77594299b42",
"v0.0.0-20220412211240-33da011f77ad") == "patch"` and `none` reversed; `("1.2.3-rc.1", "1.2.3")` and
`("2.0.0rc1", "2.0.0")` are `patch`; `("1.2.3-rc.9", "1.2.3-rc.10")` and `("2.0.0rc1", "2.0.0rc2")` are `patch`;
`("1.2.3", "1.2.3-rc.1")`, `("v2.0.0+incompatible", "v2.0.0")` and `("1.0.0", "1.0.0.post1")` are `none`. A
record parsed by `go.parse_outdated` from a `go list -m -u all` line with those two pseudo-versions lands in
`safe` as `patch update`, not in Skipped as `up to date`. The existing "cannot order" tests stay green.

### Edge cases

- Categorize is a pure function; a second run gives the same buckets.
- An uncovered location keeps its own group (`categorize.py:162`); the split applies inside each group.

---

## Batch 3: apply and the commit phases (#172, #163, #165, #167's dependencies items)

### #172 re-record the four Go fixtures with govulncheck v1.10.0

The condition in the issue is met (Evidence), so this is a task, first in the batch so that later tasks run on
the new recordings. Build v1.10.0 into a scratch `bin/`, re-run the three #166 scans (`ginmod`; `ginmod` with
`GOTOOLCHAIN=go1.26.4`; `nofixmod`) and the `tmi-clone` scan, trim with the #166 trimmer
(`i166/make_fixtures.py`, pointed at the new raw files), and replace the four fixtures. Then compare message
shapes: the key set of every `config`, `osv` and `finding` message, v1.9.0 against v1.10.0, and put the
differences (or "none") in the closing comment. Expected values in `tests/test_bump_eco_go.py` move only if the
database moved; both recordings report `db_last_modified` `2026-12-04T21:12:45Z`, so they should not. If the
#166 scratch is gone or v1.10.0 cannot reach the database when the task runs, the task becomes "comment and
leave open".

### #163 Go `apply` re-vendors a vendored module

In `go.py:449-467`, when `<root>/vendor/modules.txt` exists, one step is added after `go mod tidy` and
`go work sync`: `go work vendor` when `go.work` exists, else `go mod vendor` (Evidence: `go mod vendor` is
refused in a workspace). The readback follows it. `filesModified` gains `vendor/` when git reports any change
under it: `changed_files` (`gitfiles.py:6-32`) treats a candidate ending in `/` as a directory and keeps it
when a dirty path starts with it (agent call, unconfirmed: a directory entry, as the issue asks, which
`git add` accepts in Phase 8).

Tests (fail before): with `vendor/modules.txt` in the fixture root, the steps are `go get`, `go mod tidy`,
`go mod vendor`, then the `go list` readback, and `filesModified` holds `vendor/` when `git status` lists
`vendor/modules.txt`; with `go.work` too the step is `go work vendor`, after `go work sync`; without
`vendor/modules.txt` no vendor step runs. `tests/test_bump_gitfiles.py`: `changed_files(["go.mod", "vendor/"])`
keeps `vendor/` for a dirty `vendor/modules.txt` and for an untracked `vendor/x/`, and drops it otherwise.

### #165 unit-scoped resets and a guard on `filesModified` (Human decision 6)

**The error return names what it dirtied (agent call, unconfirmed; needed to apply the decision).** Today an
`apply` that fails returns `"filesModified": []` (`go.py:458`, `python.py:473-477`, `node.py:605-609`) while
the tree holds partial changes, so the skill cannot reset "only that unit's `filesModified`". The error return
now carries the git-verified changed files of that unit's candidates, the same list a success would carry.
`applied` stays `[]`, and Phase 8 still stages nothing from an `error` result.

**`SKILL.md` Phase 7.** Every `git checkout -- .` (`:261`, `:270`, `:275`, `:282`) becomes a reset of this
unit's files, one entry of its apply result's `filesModified` at a time (agent call, unconfirmed: the recipe):

1. When git tracks the entry (`git ls-files --error-unmatch -- <entry>` exits 0; a directory holding tracked
   files counts): `git checkout -- <entry>`.
2. Then `git clean -fdq -- <entry>` removes what the failed step created (a new lockfile, new files under
   `vendor/`), unless that path, or anything under a directory entry, was already untracked when Phase 7 began.
   The skill records `git ls-files --others --exclude-standard` once at the start of Phase 7 for this; Phase 2's
   stash does not take untracked files (`SKILL.md:111`), so such a file is the user's. It is left alone and
   named in the report.

The entries are not passed to one `git checkout`: probed on 2026-12-07 (git 2.56.1), `git checkout -- tracked.txt
untracked.lock` exits 1 (`pathspec 'untracked.lock' did not match any file(s) known to git`) and restores
nothing, and `changed_files` reports untracked candidates. Nothing is run when the list is empty. A reset never
names a path of another unit.

**`SKILL.md` Phase 8.** The no-change guard (`:297`) reads: no surviving apply result has a non-empty
`filesModified`. A unit whose `filesModified` is empty contributes nothing to the commit message; its `applied`
specs are reported as already at their target (agent call, unconfirmed). After staging,
`git diff --cached --quiet` exiting 0 is treated as the guard too. One commit per run, as today.

Tests (fail before): each adapter's failure test expects the dirty candidates in `filesModified` on an `error`
result (today `[]`). A prose test: `SKILL.md` contains no `git checkout -- .`; Phase 7 names the unit's
`filesModified` for every reset and gives the two-step recipe, the rule for a path that was untracked before
Phase 7 included; Phase 8's guard names `filesModified` and `git diff --cached --quiet`.
`contracts.md:190` (the apply row) is updated and pinned.

Second run, overlap, leftovers: a reset is idempotent; two units never share a file (Go `go.mod`, `go.sum`,
`vendor/`; one Node lockfile and its manifests; one `pyproject.toml` and `uv.lock` per Python project); a run
killed between an apply and its reset leaves a dirty tree. When the next run switches to the base branch,
Phase 2 stashes it and restores it at the end (`SKILL.md:110-111`, `:409`). A run that stays on the current
branch (`MODE=direct`) does not stash, today or after this change: leftovers in a unit's files are then bumped
over and committed with that unit, and a user's own uncommitted edit to a failing unit's lockfile is lost by the
reset. Before this change the reset lost every uncommitted edit in the tree. Listed in the closing comment.

**Update 2026-12-07 (batch 3 branch review; supersedes the sentences above on leftovers, the `:429-431` skip
rule and the Phase 8 sentence "already at their target").** Two controller rulings changed the mechanism after
Task 15 (agent calls, reported to Eric): first a snapshot of dirty and untracked paths taken before Phase 7, skipped
by the reset and unstaged in Phase 8; then, because the branch review showed no skip or unstage rule can handle a
user's edit to a file the apply also changes (a failed unit left half reset and then bisected wrongly; a
partial-unit commit whose message names a bump it lacks), a preflight in its place. What landed:

- Preflight: before the first apply, `git status --porcelain --untracked-files=all` over every path a bump may
  write (each detected project's manifest and lockfile, `go.work`, `go.work.sum`, in-repository workspace
  members, `vendor/`). Any modified, staged or untracked path stops the run before any apply, names the paths and
  says to commit or stash them first. Unrelated dirty files are allowed. The snapshot, the skip in the reset and
  the Phase 8 unstage are removed.
- Resets touch only the failing unit's `filesModified` (Human decision 6, unchanged); the guarantee that none of
  those paths held the user's work comes from the preflight.
- Phase 8 stages the passing units' `filesModified`, runs `git diff --cached --quiet -- <paths>` as the
  no-empty-commit guard and commits with `git commit -m <message> -- <paths>`, so a user's own staged work is
  never committed. One commit per run.
- Go workspaces: `go.work`, `go.work.sum` and each member's `go.mod` and `go.sum` are candidates, a member inside
  the repository only. A member outside it (`use ../x`) is not this repository's file, so it is neither reset,
  staged nor reported; the in-repository limit is a known limit (a submodule member is not handled separately).
  `changed_files` raises when `git status` fails inside a repository, so an apply never returns unverified
  candidates.
- Leftovers of a killed run in `MODE=direct` (and in `MODE=pr` started on the base branch, where Phase 2 does not
  stash): the leftover manifest, lockfile or `vendor/` change is on the preflight list, so the next run stops
  there before applying anything, and so does every later run until the user commits or discards it. Nothing is
  bumped over, committed or lost. This replaces the earlier text above ("bumped over and committed", "lost by the
  reset"), and the first interim behavior (a "nothing to update" report with the bumps left uncommitted in the
  tree). When a run switches to the base branch, Phase 2 still stashes the tracked leftovers first; untracked ones stay and stop the preflight.
- Cost if the ruling is wrong: a run refuses until the user commits or stashes the named files.
- The closing comment for #165 describes this behavior.

### #167, the dependencies items (the issue stays open until batch 6)

| Bullet | Change | Test |
|---|---|---|
| `installed_versions(json_text, mgr="pnpm")` (`node.py:380`) | `mgr` is required; a value other than `pnpm` or `npm` raises `ValueError` | the unknown value raises; the seven test calls without `mgr` (`tests/test_bump_eco_node.py:346-424`) pass it |
| `_PRE` reads any word starting with `a` or `b`; epochs ignored (`python.py:26`, `:35-48`) | the marker must not be followed by another letter, and `c`, `preview` are added; an epoch `N!` is read and leads the key (agent call, unconfirmed) | `1.0.0.build5` and `1.0.0-abc` are releases; `1!1.0 > 2.0` |
| a pre-release target is reached by an earlier pre-release (`2.0.0rc1` for `2.0.0rc2`) | the key's last element is `(rank, number)`: `dev` 0, `a` 1, `b` 2, `rc` 3, a release `(4, 0)` | `release_key("2.0.0rc1") < release_key("2.0.0rc2") < release_key("2.0.0")`; `_verify` reports `2.0.0rc1` as `below target` for `==2.0.0rc2` |
| no test for the mixed fork, or a Go `Replace` with neither `Version` nor `Path` | tests only | `{weird, 1.0}` against a target `2.0` gives `installed versions unreadable` (`python.py:126-127`); the Go record gives `replaced` with `installed == [""]` (`go.py:390-392`). Each is checked by breaking the named line once |
| Go and Python readback parsers are tested on hand-written input | recorded fixtures: `go list -mod=readonly -m -e -json=Path,Version,Replace,Error` (a plain module, a replaced one, an unknown one), `pip list --format json`, a real `uv.lock` | `parse_modules`, `listed_versions` and `locked_versions` read them |
| Go `-json=<fields>` needs Go 1.19 | `dependencies/requirements.json` gains an optional `go` tool with `version_pattern` `go(\d+\.\d+)` and `min_version` `1.19` (agent call, unconfirmed: the file lists no ecosystem tool today) | `uv run pytest tests/test_env_check.py -q` and `bash scripts/verify-marketplace.sh` |
| the 12-06 spec's uv "what is wrong today" text is stale | `docs/superpowers/specs/2026-12-06-backlog-157-162-design.md:83-86` gains a dated note that the exact pin was reversed at the branch review and uv is given the name alone (`python.py:459-462`) | none |

---

## Batch 4: the `.local/` rule (#179, #180)

### The rule (Human decisions 5 and 5a)

For a target directory:

1. `git rev-parse --is-inside-work-tree` does not print `true`:
   - `git rev-parse --git-dir` succeeds (the directory is inside `.git/`, a bare repository, or a submodule's
     git directory): **refuse**. The message names the directory and says there is no work tree here and to run
     from a checkout or name one.
   - it fails (no repository, or no git): `<target>/.local`, as today.
2. Otherwise `local = <top level>/.local`. When that is a directory, it is the answer.
3. Otherwise ask `--path-format=absolute --git-dir` and `--git-common-dir`. `<parent of the common dir>/.local`
   is the answer only when all of these hold:
   - the two differ (this is a linked worktree);
   - the common dir's basename is `.git` (a normal checkout's worktree), **or** the common dir is itself a bare
     repository (Human decision 5a);
   - `<parent of the common dir>/.local` is a directory.
4. Otherwise `<top level>/.local`. The choice is still for the whole directory.

"Is itself a bare repository" is read with `git --git-dir=<common dir> rev-parse --is-bare-repository` printing
`true` (agent call, unconfirmed: the decision names `core.bare=true`; this command reads that setting wherever
git keeps it, `config.worktree` included, see Evidence). A failure of that command counts as not bare.

Applied to the table in Evidence: a submodule, a `--separate-git-dir` checkout and the linked worktrees of both
get their own top level's `.local`; a linked worktree of a normal checkout and of a bare repository, whatever
the bare directory is named, fall back as before. The `bare-worktree` case #161 pinned
(`tests/local_dir_fixtures.py:72-88`) does not change.

### What remains, flagged

- A `--separate-git-dir` whose directory is itself named `.git`, with a linked worktree, still falls back to
  that directory's parent. The conditions cannot tell it from a main checkout; git itself uses the same suffix
  rule to name the main worktree. Accepted and listed in the closing comment.

### Every reader changes together

| Reader | Where | Refusal with no work tree |
|---|---|---|
| resolver, the reference | `scripts/runfiles.py:676-689` and the seven generated copies | `RunFilesError` |
| `env_check.py` | `environment/scripts/env_check.py:346-382` | a repo-scope entry is `missing` or `degraded` with the detail `no work tree here (inside .git/ or a bare repository); run from a checkout` |
| `refresh_gh_projects.py` | `issues/scripts/refresh_gh_projects.py:94-119`, `:244-250` | exits 0 and refreshes nothing; says why under `--verbose` (a session-start hook must not fail the session; agent call, unconfirmed) |
| `repo-state.sh` | `session/scripts/repo-state.sh:264-277`, `:230-238` | exit 2 with the message on stderr (exit 2 is what it does today outside a repository) |
| the snippet | `tests/test_local_dir_rule.py:112-123` and five `SKILL.md` files (`issues/skills/create-issue`, `test-ui/skills/vrt`, `test-api-workflows/skills/init`, `api-workflows`, `arazzo`) | prints the message on stderr and exits 1 |

`env_check.py` and `refresh_gh_projects.py` keep their own few lines (#161's confirmed call: no resolver copy
for `environment` or `issues`); the conformance test is what holds them to the resolver. `repo-state.sh` sets
`MAIN_ROOT` to the parent of the common dir only under the conditions of step 3, and keeps its bare-repository
worktree. Only `local_dir` refuses: `resolve_target`
(`scripts/runfiles.py:293-301`) still returns the directory itself inside `.git/` (agent call, unconfirmed;
the decision is about `.local/`).

The new snippet, identical in the test and in the five files:

```bash
if [ "$(git rev-parse --is-inside-work-tree 2>/dev/null)" = true ]; then
  top=$(git rev-parse --show-toplevel)
  LOCAL=$top/.local
  if [ ! -d "$LOCAL" ]; then
    gitdir=$(git rev-parse --path-format=absolute --git-dir)
    common=$(git rev-parse --path-format=absolute --git-common-dir)
    main=$(dirname "$common")/.local
    bare=$(git --git-dir="$common" rev-parse --is-bare-repository 2>/dev/null)
    if [ "$gitdir" != "$common" ] && [ -d "$main" ]; then
      if [ "$(basename "$common")" = .git ] || [ "$bare" = true ]; then LOCAL=$main; fi
    fi
  fi
elif git rev-parse --git-dir >/dev/null 2>&1; then
  echo "no work tree here ($PWD is inside .git/ or a bare repository); run from a checkout" >&2
  exit 1
else
  LOCAL=$PWD/.local
fi
```

This block was run on 2026-12-07 over every shape in the Evidence table with a `.local/` planted beside each
common dir: the worktrees of `main`, `bare/repo.git`, `dotbare/.git` and a bare repository using
`extensions.worktreeConfig` answered the planted directory; the submodule, the separate git dir and their
worktrees answered their own top level; `main/.git`, `bare/repo.git` and `super/.git/modules/s` exited 1 with
the message. Each skill that carries it says, beside the block, that a non-zero exit stops the skill with the
message shown.

### #180 the conformance matrix

`tests/local_dir_fixtures.py` gains cases, and `tests/test_local_dir_rule.py` drives every reader through all
of them:

- `submodule`, `submodule-worktree`, `separate-git-dir`, `separate-git-dir-worktree`: each with a `.local/`
  planted where today's rule looks (`super/.git/modules/.local`, `sepgit/.local`); the expected answer is the
  case's own top level. `repo-state.sh` must not run a `state-checks.sh` planted there.
- `bare-worktree` (unchanged: falls back, Human decision 5a), and two more that fall back:
  `dotgit-bare-worktree` (a bare repository in a directory named `.git`) and `bare-worktreeconfig-worktree` (a
  bare repository whose `core.bare` is in `config.worktree`).
- `plain` (a repository with no worktree and no `.local/`): the fixture builds it today as `other`, and no test
  uses it.
- a subdirectory of every case that has a work tree (the #161 spec asked for it; today only two have one).
- Refusal cases, a separate table: `main/.git`, `main/.git/objects`, the bare `repo.git`, and
  `super/.git/modules/s` (where `--show-toplevel` succeeds but there is no work tree). Each reader refuses in
  its own way (table above); the snippet and the resolver agree, which they do not today (`$PWD/.local` against
  the fallback).

The expected value of a case is still what `runfiles.local_dir` answers, and `test_the_fixture_is_what_it_claims`
pins the new cases' answers by hand, so a wrong resolver cannot make every reader agree on a wrong directory.

The phrase test (`tests/test_local_dir_rule.py:314-324`) knows two loose phrasings and two files. It covers
every file in `SNIPPET_FILES` and `PHRASE_FILES`, and its pattern becomes: `in the project root`,
`the repository's top level`, `at the git top level`, `at the top level`, `repository root`, `repo root`
(agent call, unconfirmed: the list). A paragraph with one of them and `.local` must hold the phrase or the
snippet's lead-in sentence.

### Documents

`docs/adr/0004-one-run-id-scheme-for-file-handling.md` gains a "#179 addendum" recording Human decisions 5 and
5a; `docs/ARCHITECTURE.md:331`, `README.md:136`, `:140`, `:169`, `:251`, `:256`,
`session/skills/go/SKILL.md:37` and `environment/skills/check/SKILL.md` say "a linked worktree of a normal
checkout or of a bare repository" where they describe the fallback, say that a submodule and a separate git
dir never fall back, and name the refusal.

### The same pattern elsewhere (listed, not changed)

`session/skills/handoff/SKILL.md:22-24`, `session/skills/go/SKILL.md:23-25` and
`session/scripts/handoff-hint.sh:29-32` find `HANDOFF.md` through the parent of the common dir. That is the
`HANDOFF.md` rule, not the `.local/` rule, and #179 does not name it. A follow-up issue is filed at landing.

### Edge cases

- No reader writes; a second or overlapping lookup gives the same answer.
- `GIT_*` variables in the environment change what git answers; the tests strip them, as today.

---

## Batch 5: fuzzing leftovers (#181, #182, #164)

### #181 read-only opens (Human decision 4)

One function in `catslib/results.py`, `read_only_uri(db: Path) -> str`, builds the URI for every read-only
open. It appends `&immutable=1` only when all of these hold for the resolved database file:

1. its name is a run database's (`run_id_of`), and no `.running` marker of that run exists beside it;
2. no non-empty `-wal` file exists beside it (agent call, unconfirmed: a narrowing of the decision. Evidence:
   an immutable reader returned a stale row while a WAL held committed content, and `fp` reclassifies a
   finished run);
3. `results.finished(db)` is true.

The four readers use it: `results._check_run_meta` (`results.py:230`), `report._connect` (`report.py:37`),
`cats_tool.open_results_db` (`cats_tool.py:163`) and the dry run of `classify_db` (`classify.py:156`).

**What the decision leaves as it is, flagged.** The issue's scenario is a closed, **unfinished** database: a
plain read-only open recreates its sidecars and the run is kept another 24 hours. Under Human decision 4 such a
run is still opened with plain `mode=ro`, so that still happens. It errs on the safe side, and the documents
now say so: an unfinished run is kept for 24 hours after its last change **or its last read**
(`test-api-fuzzing/skills/run/SKILL.md:163`, `report/SKILL.md:18-19`). For a finished run the sidecars a
reader left never affected retention (`may_be_running` returns at `results.py:134-135`); the gain there is that
readers stop creating them.

Tests (fail before): each of the four readers, on a finished, cleanly closed WAL database with no marker,
leaves no `-wal` and no `-shm` (today each creates both). With a marker, with an unfinished database, or with a
non-empty `-wal`, `read_only_uri` has no `immutable`, and a row committed only to the WAL is read.

**Torn reads beside `fp` classify (#190, human decision, Eric, 2026-12-19).** A non-dry `classify_db` touches
`<db>.classifying` (`results.classifying_marker`) before its first write and removes it in a `finally`;
`read_only_uri` returns plain `mode=ro` while it exists, so a reader that starts during the write never opens
immutable. A reader already open with `immutable=1` when the write starts stays exposed (documented in the
docstring). A finished run with no marker still opens immutable, so #181's no-sidecar behavior is unchanged. A
crashed classify leaves the marker, which only costs readers the immutable open until the next classify of that run
re-touches and removes it. Overlapping classifies share one marker; the first to finish removes it, a window the
SQLite write lock keeps small.

### #182 a prune killed midway leaves files no pass removes

A new `runner.prune_leftovers(results_dir, *, now=None, dry_run=False) -> list[Path]` removes, once older than
`runfiles.KEEP_SECONDS`:

- a `-wal` or `-shm` file whose database (the name without the suffix, a run database name) does not exist;
- an HTML report of a run that has neither a database nor a raw report directory (agent call, unconfirmed: the
  issue names sidecars "and companions"; a prune killed after the raw report and before the HTML file leaves
  exactly this).

Regular files only, by `lstat`; never a link; never raises. It is called beside `prune_orphan_reports` at both
call sites (`runner.py:1217`, `cats_tool.py:432-436`), under the same `keep > 0` gate; its removals are logged
and are not added to the "Pruned N old run database(s)" count.

Tests (fail before): a `-wal` and `-shm` with no database, 25 hours old, are removed; the same files one hour
old stay; sidecars of an existing database stay; a symlink named like a sidecar stays; an orphan HTML report 25
hours old goes. Second run: nothing left to remove. Overlap: `unlink(missing_ok=True)`.

### #164 a liveness lock for the headers file (Human decision 2)

- **Holding it.** `_execute_marked` (`runner.py:1078-1131`) opens `<scratch>/cats-run.lock` (create, mode
  0600) and takes `fcntl.flock(fd, LOCK_EX | LOCK_NB)` (see the amendment below) **before** `write_headers_file`, and closes it in the `finally`
  that unlinks the headers file (`runner.py:1129-1131`), after the unlink. The descriptor is passed to the CATS
  child (`pass_fds`), so the lock outlives a killed `cats_tool.py` for as long as CATS itself runs (agent call,
  unconfirmed: it serves both readings of "the running CATS process"). Any exit of both processes, SIGKILL
  included, releases it.
- **Sweeping.** `sweep_stale_headers` (`runner.py:912-945`), per earlier run that has a `cats-headers*` file:
  open that run's `cats-run.lock` and try `flock(LOCK_EX | LOCK_NB)`.
  - Taken: the run is dead; its headers files are removed now, whatever their age.
  - `EWOULDBLOCK`: the run is live; nothing is removed, whatever its age.
  - No lock file (a run from before this change), `fcntl` missing, or any other `OSError`: the 24-hour rule of
    #159 decides, as today.
- **Amendment 2026-12-07 (batch 5 review, supersedes the blocking `flock` wording above and in the plan).** The
  runner takes `LOCK_EX | LOCK_NB`, never blocking. When the lock cannot be taken (busy, `ENOLCK`, any `OSError`),
  it logs a warning naming the path and runs unlocked, and the sweep falls back to the 24-hour age rule. A lock
  file that call created is unlinked again on that failure (`O_EXCL` tells it apart from one already there, which
  is left alone), so the next sweep finds no lock to ask rather than an unlocked file that reads as a dead run.
- The lock file is empty, stays in the scratch and is pruned with the run. The sweep still matches names itself,
  never recurses and never follows a link; the lock file is opened with `O_NOFOLLOW`.

Tests (fail before): a leftover headers file whose lock is free and whose run changed a minute ago is removed
(today it is kept for 24 hours); one whose lock is held by another process (a child that holds `flock`) is kept
even when 25 hours old; a leftover with no lock file follows the 24-hour rule both ways; `execute` holds the
lock while CATS runs (the fake CATS child tries the lock and fails) and it is free afterwards; the lock file is
mode 0600. Harness: the lock-holding child is a recorded-behavior test helper with its own start and stop
checks.

Second run, overlap, leftovers: the sweep takes a lock only for a run that has a headers file, and a run writes
its headers only after it holds its lock, so a sweep never takes a starting run's lock away from it; the
runner's `flock` is non-blocking (see the amendment above), so a sweep that holds the lock for a moment makes the run go unlocked. A killed sweep releases
the lock with its process. What remains: the file is removed when the **next** run starts, not at the kill.

### Documents

`test-api-fuzzing/skills/run/SKILL.md:186-192` (the headers sweep: at once when the earlier run is dead, the
24-hour rule only for a run without a lock), `:160-166` and `report/SKILL.md:16-19` (#181's "or its last
read"; #182's leftovers), `docs/ARCHITECTURE.md:330` if it names the sweep. `tests/test_cats_leftovers_docs.py`
and `tests/test_cats_retention_docs.py` pin the new sentences.

---

## Batch 6: resolver and structure-test minors (#184, #183, the rest of #167)

### #184

| Bullet | Change | Test |
|---|---|---|
| `_record_plugin` refuses a held claim when no record exists (`runfiles.py:542-556`) | on a held claim it looks again up to five times, 20 ms apart: a record that appears means another session won, and it returns; a claim still held with no record is refused with a message that says the claim was held for the whole wait and is a leftover unless another session is still writing (agent call, unconfirmed: the wait) | with `os.link` answering `ENOTSUP`: a claim that a patched `time.sleep` replaces with the record is not an error (fails before); a claim that stays is refused with the new text |
| `gen_runfiles.py` fixed staging name (`gen_runfiles.py:32-46`) | the staging name is per process (`.runfiles.py.<token>.staging`, `secrets.token_hex`); a staging file older than 60 seconds, including the old fixed name, is removed at the start of a write; the docstring states both and that concurrent generators end with identical copies (agent call, unconfirmed) | eight generators started together on a copy of the tree all exit 0 and every copy is byte-identical (fails before with `FileNotFoundError` in some runs; the test loops to make that reliable); a fresh foreign staging file is left alone, an old one is removed |
| `_read_run` and a root spelled inside the target (`runfiles.py:663`) | none | `load_run` with a root spelled inside the manifest's target (a symlinked spelling) raises `lies inside the target`; checked by removing the `_refuse_root_inside` call once |
| the prune retry and other errors (`runfiles.py:1136-1161`) | none | `shutil.rmtree` patched to raise `PermissionError`: called once, the path is in the failures; checked by widening the `except` once |
| `layout: true` or `1.0` (Human decision 8) | a sentence in the docstrings of `_manifest_of` and `prune`: such a manifest is another layout, is never reclaimed, and that is intended | `tests/test_runfiles_lifecycle.py:1432-1438` parametrized over `True` and `1.0` |

Every resolver edit is regenerated into the seven copies.

### #183 (tests only; the real tree passes today)

| Bullet | Change |
|---|---|
| detection is syntactic | `imports_runfiles` becomes `uses_runfiles`: also `importlib.import_module("runfiles")` and `__import__("runfiles")` with a literal, a relative import, an import of a module of the same plugin that itself uses runfiles (followed with a visited set), and a `.sh` whose text names `runfiles.py`. The scan adds the top-level `scripts/` directory. Every script it newly finds is read and put in `CONSUMERS` or `NO_RUN_FILE_READS` with a reason |
| library exemptions match a directory name at any depth | `lib_dirs` becomes a table of repository-relative module paths with a reason each, so a new module under `depscanlib`, `catslib` or `bumplib` that uses runfiles fails until it is listed |
| same-named scripts merge | `entry`, `consumers`, `NO_RUN_FILE_READS` and `READER_SOURCES` are keyed on the repository-relative path |
| `subparser_names` drops a non-literal `add_parser` | it raises `ValueError` naming the file and line |
| "e.g." ends a sentence | `_SENTENCE_END` does not match after `e.g`, `i.e`, `etc`, `vs` |
| backtick spans paired by global parity | spans are paired inside the sentence being judged, so a stray backtick shifts nothing after its own sentence |

Each helper change gets a unit test on a small source written to `tmp_path` that fails on today's helper.

### #167, the rest (`Closes #167`)

| Bullet | Change |
|---|---|
| `tests/test_run_report_whole.py:418-422` asserts only `checked >= 1` | `_check_raw_controls` also returns how many bare `/cells` controls it checked; the test asserts exactly one. Checked by skipping the bare branch once |
| `tests/test_report_skills.py:166` usage regex has no boundary; the failure message lost the line length | the pattern ends `(?=\s|$)`; the failure lists `name:line (length)` |
| `tests/test_contract_refs.py:13`, `:439` insert `tests/` into `sys.path` | both inserts go (`pyproject.toml:76-81` covers `tests`); the `discover/scripts` insert stays |
| `tests/test_run_report_inputs.py:575-592` | two cases: only `synthesis.exposure.json` loaded, only `synthesis.json` loaded; each gives no synthesis note (`runreport/inputs.py:450`) |
| `tests/run_report_fixtures.py:213-217` | the docstring names `summaries` |
| plugin-root prefix (Human decision 7) | below |

**Plugin root (Human decision 7).** Of the twenty-nine mentions (Evidence), fifteen tell the agent to read a
bundled file while it works and get the prefix: the thirteen in `discover` (`access-matrix:53`, `:62`,
`config:88`, `journeys:56`, `network:88`, `package:202`, `personas:58`, `security:90`, `:108`, `service:101`,
`stack:62`, `:67`, `topology:50`) and the two in `test-integration` (`conventions:35`, `state:39`). Fourteen
are passing prose that says where a bundled script lives, next to a command that already carries the prefix,
and stay: `environment/skills/check:16`, `:43`; `issues/skills/backlog:14`; `localization/skills/analyze:10`,
`:12`, `:16`, `backfill:14`, `:15`, `:197`, `coverage:8`, `:12`, `:14`; `session/skills/go:15`, `handoff:14`.
Which side each line falls on is an agent call, unconfirmed.

The structure test (`tests/test_plugin_structure.py`): in every tracked `SKILL.md`, a path token that names an
existing file under the skill's plugin root and is not preceded by `${CLAUDE_PLUGIN_ROOT}/` must be in a table
`PASSING_MENTIONS = {(skill file, path): (count, reason)}`. An unlisted mention fails, a listed one that is
gone fails, and a count that moved fails. It fails before the fifteen edits and passes after.

---

## Batch 7: session idle-handoff, Codex adapter (#125)

| Bullet | Change |
|---|---|
| upstream "hooks move to the exec server" | not implemented: a comment on the issue, and a follow-up issue to watch upstream |
| `codex queue` has no timeout (`idle-handoff.sh:322`) | `perl -e 'alarm shift; exec @ARGV' "$qt" codex queue ...`, `qt` from `SESSION_IDLE_QUEUE_TIMEOUT` (default 30, digits only). A timeout is a failed queue: `fired` and `delivered` are removed. perl is already a declared requirement (`session/requirements.json:18`) |
| a typed prompt inside the 120 s window is taken for the wake turn (`:345-351`) | for `--harness codex`, a fresh `delivered` marker keeps `fired` only when the payload contains the wake text's fixed start, `Idle watchdog (session plugin): this session has been idle about` (Evidence: the queued turn's prompt is the queued text). The Claude adapter is unchanged: its wake turn's prompt is not recorded anywhere, so matching it would be a guess (agent call, unconfirmed) |
| PID reuse (`:308-315`) | `do_arm` records `ps -o lstart= -p <tui>` with the PID; at the deadline the PID must be alive, still `codex`, and have the same start time |
| `codex_tui_pid` runs twice per arm (`:245`, `:626`) | `main` keeps the guard's answer in a variable that `do_arm` reads |
| self-test sleeps a fixed second (`:579`) | it polls up to 5 s for `fired` to be absent |
| `test_codex_no_queue_when_tui_dead` (`tests/test_session_scripts.py:937-946`) | also asserts `armed` is absent |
| `codex_env` drops whole PATH directories (`:898`) | a directory that holds `codex` is replaced by a scratch directory of links to its other executables (agent call, unconfirmed: the way to build "a minimal tool dir" without listing tools by hand) |
| no test for a cancel during the queue call, or an end during the sleep | two tests: a fake `codex` that waits on a marker while a typed `cancel` arrives (`queued` once, `fired` absent, `canceled-at` present); `end` while the sleeper waits (exit 0, no output, nothing queued, the state directory gone) |

A timed-out `codex queue` that did deliver leaves `fired` cleared, so the next idle period sends one more
handoff; that is the existing behavior for any failed queue.

Second run, overlap, leftovers: unchanged from #118. A newer arm, a cancel or an end silences an older sleeper;
`delivered` and `fired` are removed on every back-out path, the timeout included.

---

## Landing order and shared files

| Order | Batch | Branch | Shares files with |
|---|---|---|---|
| 0 | this design (spec and plan) | `docs/backlog-bugs-design` | — |
| 1 | failed audits | `fix/deps-failed-audits` | `go.py`, `node.py`, `python.py`, `SKILL.md`, `contracts.md` with batches 2 and 3 |
| 2 | categorize | `fix/deps-categorize` | `SKILL.md`, `contracts.md` with 1 and 3; Go fixtures with 3 |
| 3 | apply and phases | `fix/deps-apply-phases` | the three adapters with 1; fixtures with 1 and 2 |
| 4 | `.local/` rule | `fix/local-dir-worktree-rule` | `scripts/runfiles.py` and its copies with 6 |
| 5 | fuzzing | `fix/cats-leftovers` | nothing outside `test-api-fuzzing` |
| 6 | runfiles and structure tests | `chore/runfiles-structure-minors` | the resolver with 4 |
| 7 | session #125 | `chore/125-idle-handoff-codex` | `tests/test_session_scripts.py` with 4 (other tests of the file) |

The ledger's order stands. Each branch is cut from `main` after the previous batch has landed, so shared files
never conflict. #172 is first inside batch 3, so batches 1 and 2 write their tests on the v1.9.0 fixtures and
batch 3 re-runs every Go test on the new ones.

## Consequences of the human decisions, to confirm

1. **Human decision 5:** resolved by Human decision 5a. The first draft made a worktree of a bare repository
   not named `.git` stop falling back; Eric kept the fallback, and nothing #161 pinned changes. See batch 4.
2. **Human decision 4:** an unfinished run that is read is still kept another 24 hours; #181 documents that
   instead of removing it. See batch 5.

## Agent calls, unconfirmed

1. Batch 1: a shared `bumplib/failures.py` (`error_tail`, `warn`); the stderr `warning: ` line as the channel
   for a partial failure (#178) and for skipped rename detection (#173); `SKILL.md` carries warnings into the
   report.
2. #173: the parser raises, and rename detection degrades to a warning instead of failing `outdated`.
3. #170, #168: the output shape decides, not the exit status; exit 0 with empty output is an error too.
4. #177: any failed uv project fails the audit verb, after every project was tried.
5. #170: every non-zero `gh api` exit is an error; no status is special-cased.
6. #174: a `meta.needsPlan` advisory is plan-only on the record path too; a package may appear in `safe` and in
   Needs Plan.
7. #169: the tail rules and `patch` as the class; Controller ruling 7 of #166 kept for an advisory with no
   record; an advisory on a record that is now `patch` follows the record.
8. #163: `go work vendor` in a workspace; `vendor/` as a directory entry in `filesModified`.
9. #165: an `error` result lists the files it dirtied; the per-entry reset recipe (`git checkout` for a tracked
   entry, `git clean -fdq` for what the step created, a file untracked before Phase 7 left alone); a unit with
   no changed file is left out of the commit message; the `git diff --cached --quiet` check.
   Updated 2026-12-07: the untracked-before-Phase-7 rule became the preflight (a dirty write path stops the run
   before any apply), and Phase 8 commits with a pathspec of the passing units' paths; see the #165 update.
10. #167: an epoch leads `release_key`; the `(rank, number)` stage; an optional `go` tool in
    `requirements.json`; which fifteen lines get the plugin-root prefix and which fourteen stay.
11. #179: the refresher exits 0 on a refusal; only `local_dir` refuses, not `resolve_target`; the `HANDOFF.md`
    lookup is left alone and gets a follow-up issue; a bare common dir is recognized with
    `git --git-dir=<common dir> rev-parse --is-bare-repository`.
12. #180: the widened phrase list.
13. #181: no `immutable=1` beside a non-empty `-wal`.
14. #182: an orphan HTML report is swept with the sidecars; `prune_leftovers` runs under the `keep > 0` gate.
15. #164: the lock file's name and place (`work/run/cats-run.lock`); the descriptor is passed to the CATS child;
    a run without a lock file, or a platform without `fcntl`, keeps the 24-hour rule.
16. #184: the five-try wait in `_record_plugin`; per-process staging names and the 60-second leftover rule in
    `gen_runfiles.py`.
17. #183: the per-file library table; the abbreviation list; scanning `scripts/`.
18. #125: the wake-text match for Codex only; the linked tool directory in `codex_env`; `Closes #125` with the
    upstream bullet moved to a follow-up issue.
19. Each batch's documents task carries the `Closes` trailers of the issues whose last piece is a document.

## Open questions

None blocks a task, and no task is parked. Two follow-up issues are filed at landing (the `HANDOFF.md` lookup,
batch 4; the upstream Codex hook change, batch 7). `dependencies/requirements.json` declares none of npm, pnpm,
pip-audit or govulncheck; that is noticed here, outside every issue in scope, and goes in batch 3's closing
comment on #167 for Eric to decide.

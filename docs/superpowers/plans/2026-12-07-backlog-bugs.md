# Backlog Bugs (2026-12-07) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close issues #170, #168, #177, #178, #173, #174, #175, #176, #169, #163, #165, #172, #167, #179, #180, #181, #182, #164, #184, #183 and #125 in seven batches, each on its own branch and its own landing on `main`.

**Architecture:** Thirty-three tasks in seven batches. A batch is one branch cut from `main` after the previous batch has landed; its last task is the landing. Tasks inside a batch run in order (they share files). Batches 1 to 3 touch only the `dependencies` plugin. Batch 4 changes the resolver's `local_dir` and every other `.local/` reader in one commit. Batch 5 touches only `test-api-fuzzing`. Batch 6 makes the second set of resolver edits. Batch 7 touches only the `session` idle-handoff hook.

**Tech Stack:** Python >= 3.10 for `bumplib` and `catslib`, >= 3.9 for the resolver (`tests/test_runfiles_python_floor.py`); `uv run` only; pytest, ruff; bash for `session/scripts/*.sh` (shellcheck). Tests use recorded tool output and stubs: none needs go, npm, pnpm, pip-audit, gh, cats or codex on the machine. Recording a fixture does need the tool; each recording command is given.

**Spec:** `docs/superpowers/specs/2026-12-07-backlog-bugs-design.md`. Read the section for your batch before starting a task; it holds the evidence, the decided behavior, the tables and the edge cases. All line numbers are at `main` commit `5758fd1`; re-find each with `rg -n` before editing.

## Global Constraints

- **No version moves.** Do not change `version` in any `plugin.json`, `.claude-plugin/marketplace.json`, or any `contract_version` (Human decision 1).
- **No pull request, and no push by an implementer.** The controller lands each batch.
- A behavior fix needs a test that fails before the fix and passes after; put both results in the task report. A test-strength item (the code is already right) records a mutation check instead: break the named line, see the new test fail, revert.
- After a bug fix, search for every other instance of the pattern (`rg`) and fix or list them.
- Reject unrecognized inputs, states and enum values by default, with a test.
- **Fixtures are recorded tool output.** Do not hand-write a fixture where the task gives a recording command. Record in a scratch directory outside the repository. Before committing a fixture run `rg -n '/Users/|/home/|/private/' tests/fixtures/bump/<file>` and expect nothing; a fixture holds no token, no private host name and no account name.
- **Resolver edits.** Tests import a generated copy of the resolver, not `scripts/runfiles.py` (`pyproject.toml:76-81`). After every edit to `scripts/runfiles.py` run `uv run scripts/gen_runfiles.py` **before** pytest, and commit the seven copies with the change. A red or green result obtained without regenerating is false. Resolver code must run on Python 3.9.
- Plugin scripts may not contain `tempfile`, `mktemp`, `gettempdir`, `getcwd`, `Path.cwd`, `/tmp`, `TMPDIR` (`tests/runfiles_structure.py`). Stage a file beside its destination under a random dot-name (`secrets.token_hex`) and `os.replace` it.
- A plugin never reads another plugin's directory by path.
- No secret values in any output, log line or test fixture: names and locations only.
- **Derived artifacts** (`CLAUDE.md`): no task adds, removes or renames a plugin or a skill. A task that edits a `SKILL.md` runs `uv run scripts/gen_codex_manifests.py --check` (item 4); a task that edits a `requirements.json` is item 7; batch 4 changes what the `.local/` rule hands every plugin, so it updates `docs/ARCHITECTURE.md`. The Mermaid graph does not change.
- American English. Stage only the files the task names; never `git add -A`. End each commit message with the attribution lines your dispatch gives you.
- Shell: the Bash tool runs zsh (no word splitting of unquoted variables; a bare word starting with `=` is a command path). Search with `rg` and an explicit path. Python through `uv run` only. Anything longer than a one-liner goes in a script file run with `bash` and `set -euo pipefail`. No GNU `timeout`: use `perl -e 'alarm N; exec @ARGV'`. Node tools come from nvm: `export NVM_DIR=~/.nvm; . "$NVM_DIR/nvm.sh"`. shellcheck: SC1091 may be ignored.

## Done gate

Per task: the task's own test files, then `uv run ruff check .` and `uv run ruff format --check .`.

At each landing, all five from `CLAUDE.md`, each result shown in the report (the full pytest run takes several minutes; start it in the background and wait for it):

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run scripts/gen_codex_manifests.py --check
bash scripts/verify-marketplace.sh
```

Batches 4 and 7 add `shellcheck session/scripts/repo-state.sh session/scripts/idle-handoff.sh` and the scripts' own self-tests (`bash session/scripts/repo-state.sh --self-test`, `bash session/scripts/idle-handoff.sh --self-test`).

## Landing procedure (the last task of each batch)

1. On the batch's branch: run the five checks; fix what they find.
2. `git checkout main && git merge --ff-only <branch>`. If `main` moved, rebase the branch onto it, rerun the five checks, and fast-forward.
3. The commits named in the tasks carry the `Closes #N` trailers; no other commit does.
4. **Controller only (Human decision 1, standing approval):** `git push origin main`; post the closing comments the landing task gives; file the follow-up issues it names; delete the merged branch (after `git log origin/<branch>..<branch>` is empty, or the branch was never pushed).
5. If the repository has `graphify-out/`, run `graphify update .`.

Before batch 1: the design branch `docs/backlog-bugs-design` (this plan and the spec) is fast-forwarded into `main` and pushed by the controller.

## Pre-flight: shared files and interfaces

| Tasks | Shared file / interface | Finding |
|---|---|---|
| 1 vs 2, 3, 4, 5 | `bumplib/failures.py` (`error_tail`, `warn`) | Task 1 creates it; the others only import it. One message shape: `<tool> failed (...); exited N: <tail>` |
| 1, 2, 13, 14 | `go.py` | ordered in one file: audit (`:436-448`), list stream (`:203-264`), apply (`:449-467`). Batch 3 re-finds lines after batch 1 |
| 3 vs 16 | `node.py` `handle("audit")` vs `installed_versions` | different functions; batch 3 after batch 1 |
| 4 vs 14, 16 | `python.py` audit vs apply error return vs `release_key` | different functions; ordered |
| 6, 11, 15 | `dependencies/skills/bump/SKILL.md`, `reference/contracts.md` | three documents tasks, one per batch, each re-finds its lines; `SKILL.md:449` is edited only by Task 6 |
| 6, 11, 15 | `tests/test_bump_contracts.py` prose pins | additive test methods |
| 7, 8, 9, 10 | `categorize.py` (`_merge`, `_place_advisory`, the record loop, `classify_bump`) | strictly in order; Task 8 changes the shape of `merged` that Tasks 7 and 9 read, so Task 9 is written against Task 8's shape |
| 7, 8, 9 vs 12 | Go fixtures `govulncheck_*.json` | batch 2 tests read v1.9.0 recordings; Task 12 re-records and re-runs every Go and categorize test |
| 13 vs 14 | `gitfiles.changed_files` gains directory candidates (Task 13); Task 14 calls it on the error path | ordered |
| 13, 14 vs 15 | the apply result (`filesModified` holds `vendor/`; an `error` result lists dirty files) | Task 15 documents exactly these two |
| 18 vs 25 | `scripts/runfiles.py` and its seven copies | batch 4 before batch 6; regenerate each time |
| 18 vs 19 | `tests/local_dir_fixtures.py`, `tests/test_local_dir_rule.py` | Task 18 adds the cases the fix needs; Task 19 widens. `SNIPPET` in the test is the single source the five `SKILL.md` files are compared with |
| 18 vs 32 | `tests/test_session_scripts.py` | different classes (`repo-state.sh` vs the idle hook); batch 4 before 7 |
| 21 vs 22, 23 | `catslib/results.py` (`read_only_uri`), `catslib/runner.py` (prune, sweep, `_execute_marked`) | Task 21 touches `runner.py` nowhere; 22 and 23 touch different functions of it |
| 23 | the resolver | not changed: the lock file lives in `runfiles.scratch(run, "run")`, which exists |
| 24 vs 20 | `docs/ARCHITECTURE.md` | different rows (`:330` run retention, `:331` `.local`) |
| 27, 28 | `tests/runfiles_structure.py`, `tests/test_runfiles_pipeline.py`, `tests/test_runfiles_structure.py` | 27 changes the import and subparser helpers, 28 the prose helpers |
| 30 vs 18 | `SKILL.md` files | disjoint: batch 4 edits `create-issue`, `vrt`, `test-api-workflows/*`, `session/go`, `environment/check`; Task 30 edits `discover/*` and `test-integration/{conventions,state}` |
| 16, 17, 29, 30 | issue #167 | spans batches 3 and 6; `Closes #167` only on Task 30 |

## Traceability

| Issue item | Task or disposition |
|---|---|
| #178 govulncheck non-zero with findings | Task 1 |
| #173 `go list` stream | Task 2 |
| #170 npm audit; #168 pnpm audit | Task 3 |
| #170 non-uv pip-audit; #177 uv path (`uv export`, non-JSON) | Task 4 |
| #170 `gh api` | Task 5 |
| batch 1 documents | Task 6 |
| #174 | Task 7 |
| #175 (three bullets) | Task 8 |
| #176 | Tasks 9, 11 |
| #169 | Task 10 |
| #172 | Task 12 (conditional; the condition was met on 2026-12-07) |
| #163 | Tasks 13, 15 |
| #165 item 1 (whole-tree reset), item 2 (guard) | Tasks 14, 15 |
| #167 `installed_versions` default; `_PRE` and epochs; pre-release target; two missing pins | Task 16 |
| #167 recorded readback fixtures; Go 1.19 in `requirements.json`; stale spec text | Task 17 |
| #179 | Task 18 |
| #180 (subdirectories, plain repository, `.git/` and bare cwd, phrase test) | Tasks 18, 19 |
| #181 | Tasks 21, 24 |
| #182 | Task 22 |
| #164 | Tasks 23, 24 |
| #184 `_record_plugin`; `_read_run` pin; prune-retry pin; `layout` true/1.0 | Task 25 |
| #184 `gen_runfiles.py` staging | Task 26 |
| #183 detection; library exemptions; same-named scripts; `subparser_names` | Task 27 |
| #183 "e.g."; backtick parity | Task 28 |
| #167 five test bullets from #157 | Task 29 |
| #167 plugin-root prefix | Task 30 |
| #125 queue timeout; wake-text match; PID reuse; double `codex_tui_pid` | Task 31 |
| #125 four test bullets | Task 32 |
| #125 upstream tracking | Not implemented: comment and follow-up issue in Task 33 |

## Second run, overlap, leftovers

The stateful changes are the unit-scoped reset (Task 15), `prune_leftovers` (Task 22), the liveness lock and the sweep (Task 23), `_record_plugin`'s wait (Task 25), the generator's staging files (Task 26) and the idle hook's state files (Task 31). What each does on a second run, on overlapping runs and from a failed run's leftovers is in the spec under its batch; each task's tests cover the cases that can be tested.

## Calls made

The human decisions are in the spec, numbered 1 to 8. Every other design call is the design agent's and is unconfirmed; the spec lists them under "Agent calls, unconfirmed" and "Consequences of the human decisions, to confirm". If Eric reverses one, change the spec first, then the task.

## Review Focus

- Batch 1: no path returns `[]` for a tool that ran and failed. The shape decides, not the exit status. No secret in an error tail.
- Batch 2: no advisory disappears and none is labeled a fix it does not have; a package may appear in two buckets, never an advisory in none.
- Batch 3: a reset never names another unit's file; nothing is committed when no file changed.
- Batch 4: every reader gives the resolver's answer on every fixture case, and refuses where it refuses; nothing planted beside a submodule's or a separate git directory is used; a bare repository's worktree still falls back (Human decision 5a).
- Batch 5: nothing of a live run is deleted; an immutable open happens only with no marker, no WAL content and a finish stamp.
- Batch 6: each resolver change is regenerated into the copies; each widened structure check was seen to fail on a planted case.
- Batch 7: every back-out path removes `fired` and `delivered`; the Claude adapter's behavior does not change.

---

## Batch 1: failed audits (branch `fix/deps-failed-audits`)

Files: `dependencies/scripts/bumplib/failures.py` (new), `ecosystems/go.py`, `node.py`, `python.py`, `codehosts/github.py`; `tests/test_bump_eco_go.py`, `test_bump_eco_node.py`, `test_bump_eco_python.py`, `test_bump_codehost_github.py`, `test_bump_contracts.py`; new fixtures under `tests/fixtures/bump/`; `dependencies/skills/bump/SKILL.md`, `reference/contracts.md`.

### Task 1: `failures.py`; govulncheck reports a partial failure (#178)

**Files:** Create `dependencies/scripts/bumplib/failures.py`. Modify `ecosystems/go.py`, `ecosystems/python.py` (`:345-349` only). Test `tests/test_bump_eco_go.py`, new `tests/test_bump_failures.py`.

**Interfaces (`failures.py`):**
- `error_tail(result, *, stdout_fallback: bool = True) -> str`: `go.py:304-310` moved verbatim, plus the flag (false: stderr only).
- `warn(text: str) -> None`: `print(f"warning: {text}", file=sys.stderr)`.

- [ ] **Step 1: Write the failing tests.**
  - `tests/test_bump_failures.py`: `error_tail` keeps the last 300 characters of stderr; falls back to stdout only with `stdout_fallback=True`; masks `://user:pw@` and `?token=`; `warn("x")` writes exactly `warning: x\n` to stderr.
  - `TestGoAuditFailure.test_a_nonzero_exit_with_findings_warns` (`tests/test_bump_eco_go.py:587`): exit 1, stdout `govulncheck_findings_gin.json`, stderr `'govulncheck: loading packages: https://u:secret@example.invalid/x: timeout\n'`. Four advisories; captured stderr has one line starting `warning: govulncheck exited 1 after reporting 4 finding(s); the scan may be incomplete: `, containing `://***@` and not `secret`. A second case with empty stderr ends `: no error text`.
  - Keep `test_a_nonzero_exit_with_findings_returns_them` (`:639`); it now also sees a warning.
- [ ] **Step 2: Run** `uv run pytest tests/test_bump_failures.py tests/test_bump_eco_go.py -q`; expect the new tests to fail.
- [ ] **Step 3: Implement.** Create `failures.py`. In `go.py` delete `_error_tail`'s body and add `from ..failures import error_tail as _error_tail, warn`; change `:446-448` as the spec's #178 section says. In `python.py:345-349` replace the `print(..., file=sys.stderr)` with `warn(...)` (same text after `warning: `).
- [ ] **Step 4: Run the two test files and ruff; commit** (`fix(dependencies): govulncheck warns when it exits non-zero after reporting findings (#178)`).

### Task 2: `go list` stream is strict (#173)

**Files:** Modify `ecosystems/go.py` (`_json_stream` `:122-136`, `parse_list_stream` `:203-228`, `_declared_paths` `:249-264`). Test `tests/test_bump_eco_go.py`.

- [ ] **Step 1: Write the failing tests** (class `TestGoRenames`, `:492`):
  - `test_a_cut_go_list_stream_is_an_error`: `text = (FIX / "go_list_json_stream.txt").read_text()`; cut it inside its second object (`text[: text.index("{", 1) + 20]`); `go.parse_list_stream(cut)` raises `ValueError` whose message contains `go list output` and `offset`. Today it returns one record.
  - `test_declared_paths_degrades_with_a_warning`: `go._run` stubbed to return that cut text; `go._declared_paths(["a@v1.0.0", "b@v1.0.0"])` returns `{}` and stderr holds `warning: go list output is unusable (` and `rename detection skipped for 2 module(s)`.
  - The complete fixture still parses to the records it gives today.
- [ ] **Step 2: Run** `uv run pytest tests/test_bump_eco_go.py -q`; expect failures.
- [ ] **Step 3: Implement.** `_json_stream(json_text, what="govulncheck output")` uses `what` in its message; `parse_list_stream` iterates `_json_stream(json_text, "go list output")`; `_declared_paths` wraps the parse in `try/except ValueError`, warns and returns `{}`. Check `parse_modules` (`:337-357`) is already strict (it returns `None`); leave it.
- [ ] **Step 4: Run the test file and ruff; commit** (`fix(dependencies): a cut go list stream is rejected, rename detection warns (#173)`).

### Task 3: `npm audit` and `pnpm audit` failures are errors (#170, #168)

**Files:** Modify `ecosystems/node.py` (`parse_audit` `:149-152`, `handle` `:585-596`). Test `tests/test_bump_eco_node.py`. Add fixtures.

**Fixtures** (record with npm 11 and pnpm 12 or later; `S` is a scratch directory):

```bash
export NVM_DIR=~/.nvm; . "$NVM_DIR/nvm.sh"
mkdir -p "$S/nolock" "$S/lock" "$S/pnolock" "$S/pempty"
printf '{"name":"probe","version":"1.0.0","dependencies":{"lodash":"4.17.15"}}\n' > "$S/nolock/package.json"
cp "$S/nolock/package.json" "$S/lock/"; cp "$S/nolock/package.json" "$S/pnolock/"
printf '{"name":"probe","version":"1.0.0"}\n' > "$S/pempty/package.json"
(cd "$S/nolock" && npm audit --json > "$S/npm_audit_fail_enolock.json" 2>/dev/null; echo "exit $?")           # exit 1
(cd "$S/lock" && npm install --package-lock-only >/dev/null 2>&1 \
  && npm audit --json --registry http://127.0.0.1:9 --fetch-retries 0 > "$S/npm_audit_fail_endpoint.json" 2>/dev/null; echo "exit $?")  # exit 1
(cd "$S/pnolock" && pnpm audit --json > "$S/pnpm.out" 2> "$S/pnpm_audit_fail_no_lockfile.stderr.txt"; echo "exit $?"; wc -c < "$S/pnpm.out")  # exit 1, 0 bytes
(cd "$S/pempty" && pnpm install --lockfile-only >/dev/null 2>&1 && pnpm audit --json > "$S/pnpm_audit_empty_project.json"; echo "exit $?")  # exit 0
```

Copy the four files into `tests/fixtures/bump/`. If pnpm prints the no-lockfile error on stdout in your version, stop and report the version and both streams; the rule below still holds, but the test must use what was recorded.

- [ ] **Step 1: Write the failing tests.** New class `TestNodeAuditFailure` (stub `node._run`, `node.detect` and `shutil.which` as `TestNpmAuditVerbReadsTheLockfile`, `:982`, does):
  - `test_npm_enolock_is_an_error`: exit 1, the ENOLOCK fixture: `RuntimeError`, message contains `npm audit failed`, `ENOLOCK`, `exited 1`.
  - `test_npm_endpoint_failure_is_an_error`: contains `ECONNREFUSED`.
  - `test_pnpm_empty_stdout_is_an_error`: `mgr` pnpm, exit 1, stdout `""`, the recorded stderr: contains `pnpm audit failed` and `ERR_PNPM_AUDIT_NO_LOCKFILE`.
  - `test_empty_stdout_with_exit_zero_is_an_error`.
  - `test_a_pnpm_project_with_no_dependencies_is_clean`: `pnpm_audit_empty_project.json`, exit 0, gives `[]`.
  - `test_an_audit_with_findings_still_parses_at_exit_one`: `npm_audit_v7_express_lodash.json` and `pnpm_audit.json` at exit 1 give what they give today.
  - `parse_audit` alone: `""`, `"[]"`, `"{}"` and `'{"metadata": {}}'` raise `ValueError`.
- [ ] **Step 2: Run** `uv run pytest tests/test_bump_eco_node.py -q`; expect failures. Then `rg -n 'parse_audit\(' tests` and list every existing call that passes an empty or key-less document; each is updated in step 3, not deleted.
- [ ] **Step 3: Implement** as the spec's "#170 and #168 Node" section: `parse_audit` raises `ValueError`; `handle` raises `RuntimeError(f"{mgr} audit failed ({e}); exited {out.returncode}: {error_tail(out)}")`.
- [ ] **Step 4: Run the test file and ruff; commit** (`fix(dependencies): a failed npm or pnpm audit is an error, not a clean result (#170, #168)`).

### Task 4: `pip-audit` failures are errors on both paths (#170, #177)

**Files:** Modify `ecosystems/python.py` (`parse_audit` `:245-273`, `_audit_uv` `:276-331`, `_parse_audit_lenient` `:354-361`, `handle` `:439-450`). Test `tests/test_bump_eco_python.py`. Add fixtures.

**Fixtures:**

```bash
mkdir -p "$S/uvnolock" "$S/emptydir"
printf '[project]\nname = "probe"\nversion = "0.1.0"\nrequires-python = ">=3.11"\ndependencies = ["idna>=3.0"]\n' > "$S/uvnolock/pyproject.toml"
uv export --frozen --project "$S/uvnolock" --format pylock.toml -o "$S/x.toml" 2> "$S/uv_export_fail_no_lockfile.stderr.txt"; echo "exit $?"   # exit 2
uv tool run pip-audit --locked "$S/emptydir" --format json --progress-spinner off 2> "$S/pip_audit_fail_no_lockfiles.stderr.txt"; echo "exit $?"   # exit 1
uv tool run pip-audit --format json --progress-spinner off -r "$S/nope.txt" 2> "$S/pip_audit_fail_invalid_requirements.stderr.txt"; echo "exit $?"  # exit 1
```

The two pip-audit stderr files name the scratch path: replace that path with `/scratch` by `sed` before copying (the only edit allowed), then copy the three files into `tests/fixtures/bump/`.

- [ ] **Step 1: Write the failing tests.**
  - `TestAuditAgainstLockfile` (`:512`): `test_a_failed_uv_export_is_an_error` (export exit 2 with the recorded stderr: `RuntimeError` containing `uv export failed in .` and `Unable to find lockfile`); `test_unusable_pip_audit_output_is_an_error` (pip-audit exit 1, stdout `""`, recorded stderr: `RuntimeError` containing `pip-audit failed in .`).
  - `TestAuditEveryProject` (`:671`): two projects, the second one's export fails: `RuntimeError` names the second project only, and the `_run` log shows both projects were tried.
  - New `TestPipAuditFailure` (non-uv): exit 1, stdout `""`, recorded stderr: `RuntimeError` containing `pip-audit failed (exit 1)` and `invalid requirements input`; exit 1 with `pip_audit.json` still gives its advisories.
  - `parse_audit("")`, `parse_audit("{}")` and `parse_audit("[]")` raise `ValueError`.
  - The test at `:620` ("a usage banner must not crash the run") is reversed: a banner on stdout is a `RuntimeError`; rename it `test_a_banner_is_an_error_not_a_clean_audit`.
- [ ] **Step 2: Run** `uv run pytest tests/test_bump_eco_python.py -q`; expect failures.
- [ ] **Step 3: Implement** as the spec's "#170 and #177 Python" section: strict `parse_audit`; `_audited(result, what)`; `_audit_uv` raises a private `_AuditFailed(project, reason)`; the `audit` branch of `handle` collects those across every project and raises one `RuntimeError` joining them with `; `. Delete `_parse_audit_lenient` and the comment at `:313`. `rg -n '_parse_audit_lenient' dependencies tests` must find nothing.
- [ ] **Step 4: Run the test file and ruff; commit** (`fix(dependencies): a failed uv export or pip-audit run is an error on both Python paths (#170, #177)`).

### Task 5: a failed `gh api` is an error (#170)

**Files:** Modify `dependencies/scripts/bumplib/codehosts/github.py:187-195`. Test `tests/test_bump_codehost_github.py`. Add fixtures.

**Fixtures** (a public repository whose alerts your token may not read, and a name that does not exist; the two stderr lines are short and are written into the test as constants):

```bash
gh api --paginate 'repos/octocat/Hello-World/dependabot/alerts?state=open&per_page=100' > "$S/gh_alerts_fail_403.json"; echo "exit $?"     # exit 1
gh api --paginate 'repos/octocat/no-such-repo-zzz/dependabot/alerts?state=open&per_page=100' > "$S/gh_alerts_fail_404.json"; echo "exit $?"  # exit 1
```

Check both bodies hold only `message`, `documentation_url`, `status`; copy them to `tests/fixtures/bump/`.

- [ ] **Step 1: Write the failing tests** in `TestGitHubCodeHost` (`:12`): `test_a_403_is_an_error` (exit 1, the fixture as stdout, stderr `gh: You are not authorized to perform this operation. (HTTP 403)`: `RuntimeError` containing `gh api dependabot alerts failed (exit 1)` and `HTTP 403`); `test_a_404_is_an_error`; `test_missing_gh_is_still_empty` (`shutil.which` gives `None`: `[]`). Find the existing test that expects `[]` for a non-zero exit (`rg -n 'returncode' tests/test_bump_codehost_github.py`) and reverse it.
- [ ] **Step 2: Run** `uv run pytest tests/test_bump_codehost_github.py -q`; expect failures.
- [ ] **Step 3: Implement** (`from ..failures import error_tail`; raise as the spec says).
- [ ] **Step 4: Run the test file and ruff; commit** (`fix(dependencies): a failed gh api call for alerts is an error (#170)`).

### Task 6: Documents; land batch 1

**Files:** `dependencies/skills/bump/SKILL.md` (`:23`, `:448-449`), `dependencies/skills/bump/reference/contracts.md` (`:189`, `:206`, `:254`). Test `tests/test_bump_contracts.py`.

- [ ] **Step 1: Write the failing prose test:** `SKILL.md` no longer contains `some failures still return empty`; it names, as failures that exit 1, an `npm audit` or `pnpm audit` that printed nothing or an error object, a failed `uv export`, unusable `pip-audit` output on either path, and a failed `gh api`; it has an Error Handling bullet containing `warning: ` and `final report`. `contracts.md`'s audit row no longer says a project with no current `uv.lock` "audits as `[]`"; the alerts row says a non-zero `gh api` exit is an error.
- [ ] **Step 2: Edit the two documents** as the spec's batch 1 "Documents" lists. `SKILL.md:23` keeps "a missing tool yields the empty contract shape" and adds "a tool that ran and failed is an error, never empty".
- [ ] **Step 3:** `uv run scripts/gen_codex_manifests.py --check`.
- [ ] **Step 4: Land** by the landing procedure. Final commit: `docs(dependencies): no failed audit reads as clean; warnings reach the report` with `Closes #170`, `Closes #168`, `Closes #177`, `Closes #178`, `Closes #173`.

---

## Batch 2: categorize (branch `fix/deps-categorize`)

Files: `dependencies/scripts/bumplib/categorize.py`; `tests/test_bump_categorize.py`, `tests/test_bump_eco_go.py`, `tests/test_bump_contracts.py`; `dependencies/skills/bump/SKILL.md`, `reference/contracts.md`. The tasks run strictly in order.

### Task 7: a no-fix advisory does not make an update a security fix (#174)

**Files:** Modify `categorize.py:168-203`. Test `tests/test_bump_categorize.py`.

- [ ] **Step 1: Write the failing tests** (class `TestAdvisoryMeta`, `:404`):
  - `test_an_update_with_a_no_fix_advisory_is_a_plain_update`: `adv` is the one advisory `go.parse_vuln` gives for `tests/fixtures/bump/govulncheck_finding_no_fix.json`; the record is `gopkg.in/square/go-jose.v2`, `v2.6.0 -> v2.6.3`, bump `patch`, ecosystem `go`. Expect `securityFixes == []`; one `safe` item with reason `patch update` and `advisory is None`; one `needsPlan` item with reason `security advisory with no fixed version`, `advisory["ids"] == ["GO-2024-2631"]`, `current == "v2.6.0"`.
  - `test_a_major_update_with_a_no_fix_advisory_is_a_plain_major`: the same advisory with a `major` record: one Needs Plan item `Major (v2.6.0 -> v3.0.0)` with no advisory, one with `security advisory with no fixed version`.
  - `test_a_needs_plan_note_is_read_on_the_record_path`: an advisory with `meta={"needsPlan": "note"}` and `fixed="v1.2.4"` beside a `patch` record: the record is `safe`, the advisory is Needs Plan with reason `note (v1.2.3 -> v1.2.4)`.
  - `test_a_fix_note_is_read_on_the_record_path`: `fixed=""`, `meta={"fixNote": "why"}`: Needs Plan reason `why`.
  - An advisory with a fix beside a `patch` record is still `security fix (<id>)`.
- [ ] **Step 2: Run** `uv run pytest tests/test_bump_categorize.py -q`; expect the first four to fail.
- [ ] **Step 3: Implement.** Add `_plan_only(adv) -> bool`. In the loop, when `adv` is plan-only: fill `current` from the record as `:176-177` does, treat `adv` as `None` for the record's own bucket, and do not add the pair to `recorded`. The `:173` path is unchanged.
- [ ] **Step 4: Run the test file, `uv run pytest tests/test_bump_cli_categorize.py -q`, and ruff; commit** (`fix(dependencies): an update whose advisory has no fix is a plain update; the advisory goes to Needs Plan (#174)`).

### Task 8: `_merge` keeps a no-fix advisory apart (#175)

**Files:** Modify `categorize.py:77-100`, `:158-203`. Test `tests/test_bump_categorize.py`.

**Interface:** `_merge(advs) -> list`: zero, one or two `Advisory` values for one group, the one with a fix first. `merged` maps each key to that list. A record consumes only an advisory that is not plan-only.

- [ ] **Step 1: Write the failing tests** (class `TestAdvisoryWithoutUpdateRecord`, `:147`, and `TestAdvisoryMeta`):
  - `test_two_ids_on_one_module_one_unfixed`: the two `golang.org/x/sys` advisories of `govulncheck_findings_gin.json` (GO-2022-0493, GO-2026-5024), the first with `fixed` blanked by `dataclasses.replace`. Expect one `securityFixes` item whose reason and `advisory["ids"]` name only `GO-2026-5024`, and one Needs Plan item `security advisory with no fixed version` with `ids == ["GO-2022-0493"]`.
  - `test_a_no_fix_advisory_is_not_skipped_behind_a_lower_patch` (Controller ruling 8 of #166): a pip-audit advisory `django`, `current="4.1.0"`, `fixed=""`, `meta={"fixNote": "pip-audit lists no fix at or above 4.1.0; highest listed fix 3.2.16"}`, and a Dependabot advisory `django`, `current=""`, `fixed="3.2.16"`, both at one location. Expect Needs Plan to hold the first with its `fixNote` as reason, and Skipped to hold `advisory already fixed (4.1.0 >= 3.2.16)` with only the alert's ids.
  - `test_a_fix_note_never_travels_with_a_fix`: across every bucket of the two cases above, no item has both `advisory["fixed"]` non-empty and `"fixNote"` in `advisory["meta"]`.
  - The existing merge tests (highest fix, first current, highest severity, ids in first-seen order) pass unchanged for a group whose advisories all have a fix.
- [ ] **Step 2: Run** the test file; expect the three to fail.
- [ ] **Step 3: Implement.** Split by `bool(a.fixed)`, merge each part with today's body, drop `fixNote` from the fixed part's `meta`. `adv_index` holds the fixed advisory when there is one, else the other. The final loop places every advisory that is plan-only, or whose pair is not in `recorded`, or that has a location. Where `:176-177` fills `current`, fill it on every advisory of the key that lacks one. Keep Task 7's tests green.
- [ ] **Step 4: Run** `uv run pytest tests/test_bump_categorize.py tests/test_bump_cli_categorize.py tests/test_bump_eco_go.py tests/test_bump_eco_python.py tests/test_bump_eco_node.py -q` and ruff; **commit** (`fix(dependencies): merging advisories never hides one without a fix (#175)`).

### Task 9: a finding on a replaced module goes to Needs Plan (#176)

**Files:** Modify `categorize.py` (`_place_advisory`, the record loop). Test `tests/test_bump_categorize.py`.

- [ ] **Step 1: Write the failing tests** (class `TestCategorize`, `:77`):
  - `test_a_finding_on_a_replaced_module_with_a_record_is_planned`: `replace_targets={"github.com/gin-gonic/gin"}`, a `minor` record for it, and the recorded GO-2023-1737 advisory (`v1.6.3`, fix `v1.9.1`). Expect the record in Skipped as `replace directive` with `advisory is None`; one Needs Plan item whose reason starts `replaced module: a replace directive overrides github.com/gin-gonic/gin` and ends `(v1.6.3 -> v1.9.1)`; `securityFixes == []`.
  - `test_a_finding_on_a_replaced_module_without_a_record_is_planned`: the same advisory, no record: the same Needs Plan item (today `transitive security fix`).
  - `test_a_replaced_module_with_no_fix_says_so`: `fixed=""`: the reason ends `(v1.6.3 -> no fixed version)`.
  - `test_a_replaced_up_to_date_record_is_skipped_without_the_advisory`: bump `none`.
  - A replaced module with no advisory is Skipped as today.
- [ ] **Step 2: Run** the test file; expect failures.
- [ ] **Step 3: Implement.** `_place_advisory(out, adv, project, covered, exclude, holds, replace_targets)`; the new branch directly after `not covered`. In the loop a record whose name is in `replace_targets` goes to Skipped with `advisory=None` and is not added to `recorded`.
- [ ] **Step 4: Run** the test file, `tests/test_bump_cli_categorize.py` and ruff; **commit** (`fix(dependencies): an advisory on a replaced Go module is reported in Needs Plan (#176)`).

### Task 10: `classify_bump` orders pseudo-versions and pre-releases (#169)

**Files:** Modify `categorize.py:9-46`, `:103-106`, `:138-139`. Test `tests/test_bump_categorize.py`, `tests/test_bump_eco_go.py`.

**Interface:** `_tail_key(version: str) -> tuple`: `(1,)` for a release; `(0, ...)` for a pre-release, by the table in the spec's #169 section. `classify_bump` calls it only when the two triples are equal and the strings differ.

- [ ] **Step 1: Write the failing tests.**
  - `TestSemver` (`:21`), the eleven pairs listed in the spec's #169 "Tests" paragraph, each with its expected class.
  - `TestGoOutdated` (`tests/test_bump_eco_go.py:18`): `go.parse_outdated("golang.org/x/sys v0.0.0-20200116001909-b77594299b42 [v0.0.0-20220412211240-33da011f77ad]\n", {"golang.org/x/sys": "indirect"})` gives one record with `bump == "patch"`; categorized alone it is one `safe` item `patch update` and `skipped == []`.
  - `TestAdvisoryWithoutUpdateRecord`: the existing "cannot order" test for the same pair as an advisory with no record still gives `cannot order ... and fix ...` in Needs Plan (it must stay green; do not edit it).
  - A record `v0.0.0-2020... -> v0.0.0-2022...` with an advisory whose fix is that second version: one `securityFixes` item `security fix (<id>)`.
- [ ] **Step 2: Run** both test files; expect the new ones to fail.
- [ ] **Step 3: Implement.** `_tail_key`; `classify_bump` returns `patch` when the triples tie and `_tail_key(latest) > _tail_key(current)`. In `_place_advisory` the "cannot order" branch becomes `elif _unordered(adv.current, adv.fixed):` and moves above every branch that reads `bump`. `rg -n 'classify_bump\(' dependencies` and read each caller (`go.py:36`, `python.py`, `node.py`): none needs a change; say so in the report.
- [ ] **Step 4: Run** every `tests/test_bump_*.py` file and ruff; **commit** (`fix(dependencies): two versions of one release are ordered by their pre-release, so a real update is not skipped (#169)`) with `Closes #169`.

### Task 11: Documents; land batch 2

**Files:** `dependencies/skills/bump/SKILL.md` (`:171`, `:232`, `:465`), `reference/contracts.md` (`:76`, and the Categories section). Test `tests/test_bump_contracts.py`.

- [ ] **Step 1: Write the failing prose test:** `SKILL.md` no longer says `(never updated or reported)`; both `:171` and `:465` say an advisory on a replace target is reported in Needs Plan as a replaced module; the Phase 5 text says an update whose advisory has no fixed version is applied as a plain update while the advisory is listed in Needs Plan; `contracts.md:76` says advisories with a fix and without one are merged apart and that `fixNote` is kept only where `fixed` is empty.
- [ ] **Step 2: Edit the documents.**
- [ ] **Step 3:** `uv run scripts/gen_codex_manifests.py --check`.
- [ ] **Step 4: Land.** Final commit: `docs(dependencies): how categorize places no-fix and replaced-module advisories` with `Closes #174`, `Closes #175`, `Closes #176`.

---

## Batch 3: apply and the commit phases (branch `fix/deps-apply-phases`)

### Task 12: re-record the Go fixtures with govulncheck v1.10.0 (#172; conditional)

**Files:** Replace `tests/fixtures/bump/govulncheck_findings_gin.json`, `govulncheck_findings_stdlib.json`, `govulncheck_finding_no_fix.json`, `govulncheck_osv_only_no_findings.json`. Test `tests/test_bump_eco_go.py`, `tests/test_bump_categorize.py`.

- [ ] **Step 1: Check the condition.**

  ```bash
  # .superpowers/ is git-ignored and exists only in the main checkout, so do not use --show-toplevel here
  I166="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.superpowers/sdd/2026-12-06-issue-166/i166"
  ls "$I166/ginmod/go.mod" "$I166/nofixmod/go.mod" "$I166/tmi-clone/go.mod" "$I166/make_fixtures.py"
  mkdir -p "$S/bin" "$S/fixtures"
  GOBIN="$S/bin" go install golang.org/x/vuln/cmd/govulncheck@v1.10.0
  "$S/bin/govulncheck" -version
  ```

  It must print `Scanner: govulncheck@v1.10.0` and a `DB updated:` line. **If the `ls` fails, the install fails, or no `DB updated:` line appears: stop.** The task is then "comment and leave open": the controller posts on #172 what failed, and no commit is made. Go on to Task 13.
- [ ] **Step 2: Record and trim.**

  ```bash
  (cd "$I166/ginmod"    && "$S/bin/govulncheck" -json ./... > "$S/gin_govulncheck_raw.json")
  (cd "$I166/ginmod"    && GOTOOLCHAIN=go1.26.4 "$S/bin/govulncheck" -json ./... > "$S/gin_go1264_govulncheck_raw.json")
  (cd "$I166/nofixmod"  && "$S/bin/govulncheck" -json ./... > "$S/nofix_govulncheck_raw.json")
  (cd "$I166/tmi-clone" && "$S/bin/govulncheck" -json ./... > "$S/tmi_govulncheck_raw.json")
  sed "s#^B = .*#B = \"$S/\"#" "$I166/make_fixtures.py" > "$S/make_fixtures.py"
  uv run python "$S/make_fixtures.py"
  ```

  Each scan must exit 0. The trimmer prints the message, `osv` and `finding` counts of each fixture; put them in the report beside the old counts (gin 9 `osv` and 9 `finding`; stdlib 3 and 7; no-fix 1 and 3; catalog-only 11 and 0).
- [ ] **Step 3: Compare shapes.** For each fixture, old and new: `jq -c 'keys' <file> | sort | uniq -c`, `jq -c 'select(.finding) | .finding | keys' <file> | sort -u`, `jq -c 'select(.config) | .config | keys' <file>`. Record every difference, or "none".
- [ ] **Step 4:** copy the four new fixtures from `$S/fixtures/` into `tests/fixtures/bump/` (the trimmer reads `gin_govulncheck_raw.json`, `gin_go1264_govulncheck_raw.json`, `nofix_govulncheck_raw.json` and `tmi_govulncheck_raw.json` from its `B` directory and writes to `B/fixtures/`); `rg -n '/Users/|/home/|/private/' tests/fixtures/bump/govulncheck_*.json` expects nothing; `rg -c '"scanner_version": "v1.10.0"' tests/fixtures/bump/govulncheck_*.json` shows 1 for all five.
- [ ] **Step 5: Run** `uv run pytest tests/test_bump_eco_go.py tests/test_bump_categorize.py -q`. If an expected value moved because the database or a message shape moved, update that expectation and name it in the report; do not weaken an assertion.
- [ ] **Step 6: Commit** (`test(dependencies): Go fixtures re-recorded with govulncheck v1.10.0 (#172)`) with `Closes #172`. The controller posts the shape comparison on #172 at landing.

### Task 13: Go `apply` re-vendors a vendored module (#163)

**Files:** Modify `dependencies/scripts/bumplib/gitfiles.py`, `ecosystems/go.py:449-467`. Test `tests/test_bump_gitfiles.py`, `tests/test_bump_eco_go.py`.

- [ ] **Step 1: Write the failing tests.**
  - `tests/test_bump_gitfiles.py` (a real temporary git repository, as its other tests use): `changed_files(["go.mod", "vendor/"])` returns `["vendor/"]` when only `vendor/modules.txt` is modified; includes `vendor/` when only an untracked `vendor/new/x.go` exists; omits it when nothing under `vendor/` changed; `vendor-other/x` dirty does not count for `vendor/`.
  - `TestApplyReadsBack` (`tests/test_bump_eco_go.py:333`): `test_a_vendored_module_is_revendored` (the fixture root has `vendor/modules.txt`: the recorded commands are `go get <spec>`, `go mod tidy`, `go mod vendor`, then the `go list` readback, in that order; with `changed_files` stubbed to echo its candidates, the candidates are `["go.mod", "go.sum", "vendor/"]`); `test_a_vendored_workspace_uses_go_work_vendor` (`go.work` too: `go work sync`, then `go work vendor`, and no `go mod vendor`); `test_no_vendor_directory_no_vendor_step`; `test_a_failed_vendor_step_is_an_error_result` (exit 1 from the vendor step: `error` starts `go mod vendor: `).
- [ ] **Step 2: Run** both test files; expect failures.
- [ ] **Step 3: Implement.** `changed_files`: a candidate ending in `/` is kept when any dirty path starts with it (porcelain lists an untracked directory as `vendor/new/`, which also starts with it). `go.py`: the step and the candidate, as the spec's #163 section says.
- [ ] **Step 4: Run** the two test files and ruff; **commit** (`fix(dependencies): go apply runs go mod vendor (go work vendor in a workspace) for a vendored module (#163)`).

### Task 14: an `error` result names the files it dirtied (#165)

**Files:** Modify `ecosystems/go.py:454-461`, `python.py:470-477`, `node.py:602-610`. Test the three adapter test files (`TestApplyReportsFailure` in each).

- [ ] **Step 1: Write the failing tests,** one per adapter: a batch whose second command fails, with `changed_files` stubbed to report the lockfile dirty: the result has `applied == []`, an `error`, and `filesModified` equal to the stub's answer (today `[]`). A failure with a clean tree gives `filesModified == []`. For uv the candidates are the project's `pyproject.toml` and `uv.lock`; for Node the lockfile and every manifest the batch had touched before the failure.
- [ ] **Step 2: Run** the three files; expect failures.
- [ ] **Step 3: Implement.** Each error return calls `changed_files(<the same candidates the success path uses>, cwd=root)`. In `node.py` `_checked` reads the `modified` set gathered so far. Update the existing assertions that pin `"filesModified": []` on an error where the stub now says otherwise.
- [ ] **Step 4: Run** the three files and ruff; **commit** (`fix(dependencies): a failed apply reports the files it left changed (#165)`).

### Task 15: Phase 7 resets one unit; Phase 8 guards on `filesModified`; documents (#165, #163)

**Files:** `dependencies/skills/bump/SKILL.md` (`:256`, `:261`, `:270`, `:275`, `:282`, `:297-299`, `:303`, `:464`), `reference/contracts.md:190`. Test `tests/test_bump_contracts.py`.

- [ ] **Step 1: Write the failing prose test:**
  - `SKILL.md` does not contain `git checkout -- .` followed by a space, a backtick or a line end (the whole-tree form) anywhere.
  - Phase 7 names a reset of "this unit's `filesModified`" (the wording you choose, pinned exactly) for the `error` case, the empty-`applied` case, bisect step 1 and the per-spec revert, and one sentence that a reset never names another unit's files.
  - Phase 7 gives the reset recipe of the spec's #165 section, entry by entry: `git ls-files --error-unmatch -- <entry>` decides whether `git checkout -- <entry>` runs; `git clean -fdq -- <entry>` removes what the step created; a path that was untracked when Phase 7 began (the skill records `git ls-files --others --exclude-standard` once, before the first apply) is left alone and named in the report. The test pins all three commands and the sentence about the earlier untracked file. Do not pass several entries to one `git checkout`: one untracked entry makes it exit 1 and restore nothing.
  - Phase 8's guard sentence contains `filesModified` and `git diff --cached --quiet`, and says a unit with an empty `filesModified` is left out of the commit message.
  - `:464` lists `vendor/` beside the lockfiles for a vendored Go module.
  - `contracts.md:190` says an `error` result's `filesModified` lists the files left changed, and that Go adds `vendor/`.
- [ ] **Step 2: Edit the documents** as the spec's #165 and #163 sections say. Keep "one commit per run".
- [ ] **Step 3:** `uv run scripts/gen_codex_manifests.py --check`; run the prose test and ruff.
- [ ] **Step 4: Commit** (`fix(dependencies): bump resets only the failing unit and commits only when a file changed (#165)`) with `Closes #165`, `Closes #163`.

### Task 16: Node `mgr` is required; Python release keys (#167, dependencies items)

**Files:** Modify `ecosystems/node.py:380`, `ecosystems/python.py:26`, `:35-48`. Test `tests/test_bump_eco_node.py`, `tests/test_bump_eco_python.py`, `tests/test_bump_eco_go.py`.

**Interface:** `release_key(v) -> tuple | None` returns `(epoch, release padded to three, stage)`; `stage` is `(0, n)` dev, `(1, n)` a or alpha, `(2, n)` b or beta, `(3, n)` c, rc, pre or preview, `(4, 0)` a release (post-releases and local parts included). `None` when there is no leading integer after an optional `N!`.

- [ ] **Step 1: Write the failing tests.**
  - `TestInstalledVersions` (`tests/test_bump_eco_node.py:342`): `node.installed_versions(text)` without `mgr` is a `TypeError`; `mgr="yarn"` raises `ValueError` naming `yarn`. Add the manager to every existing call that omits it (pnpm for the `pnpm*` fixtures and the hand-written pnpm shapes).
  - `TestReleaseKey` (`tests/test_bump_eco_python.py:748`): `1.0.0.build5` and `1.0.0-abc` equal `1.0.0`; `2.0.0a1 < 2.0.0b1 < 2.0.0rc1 < 2.0.0rc2 < 2.0.0`; `1.0.dev1 < 1.0a1`; `2.0.0c1 == 2.0.0rc1`; `1!1.0 > 2.0`; `2.0.0.post1 >= 2.0.0`; `release_key("abc") is None`. Update any existing assertion that compares a key with a literal tuple.
  - `TestUvApplyReadsBack` (`:781`): a lock at `2.0.0rc1` for the spec `x==2.0.0rc2` is `below target` (today applied).
  - Pins (mutation-checked): `TestUvApplyReadsBack.test_a_fork_with_an_unreadable_version_below_target_is_unreadable` (`{"weird", "1.0"}` against `==2.0`: reason `installed versions unreadable`; break `python.py:127` to see it fail); `TestApplyReadsBack.test_a_replace_with_neither_version_nor_path` (`tests/test_bump_eco_go.py:333`: a readback record `{"Path": ..., "Version": "v1.0.0", "Replace": {"Dir": "../x"}}` is reported `replaced` with `installed == [""]`, never `applied`; `go.py:390-392`; break the `or ""` at `go.py:392` to see it fail).
- [ ] **Step 2: Run** the three files; expect the behavior tests to fail.
- [ ] **Step 3: Implement.** `installed_versions(json_text: str, mgr: str)` with the check first. `_PRE` and `release_key` as the interface says; `pick_fix` and `_verify` need no change beyond what the key gives them, but run their tests.
- [ ] **Step 4: Run** the three files and ruff; **commit** (`fix(dependencies): installed_versions needs its manager; Python release keys order pre-releases and epochs (#167)`).

### Task 17: recorded readback fixtures; Go 1.19 requirement; stale spec text; land batch 3

**Files:** Add `tests/fixtures/bump/go_list_readback.json`, `pip_list.json`, `uv_lock_readback.lock`. Modify `tests/test_bump_eco_go.py`, `tests/test_bump_eco_python.py`, `dependencies/requirements.json`, `docs/superpowers/specs/2026-12-06-backlog-157-162-design.md:83-86`.

**Fixtures:**

```bash
mkdir -p "$S/gomod" && cd "$S/gomod"
printf 'module example.com/readback\n\ngo 1.21\n\nrequire (\n\tgolang.org/x/text v0.13.0\n\tgolang.org/x/sys v0.21.0\n)\n\nreplace golang.org/x/sys => golang.org/x/sys v0.20.0\n' > go.mod
printf 'package main\n\nimport (\n\t_ "golang.org/x/sys/cpu"\n\t_ "golang.org/x/text/language"\n)\n\nfunc main() {}\n' > main.go
go mod tidy
go list -mod=readonly -m -e -json=Path,Version,Replace,Error golang.org/x/text golang.org/x/sys example.com/not-a-dependency > "$S/go_list_readback.json"; echo "exit $?"
mkdir -p "$S/uvproj" && cd "$S/uvproj"
printf '[project]\nname = "probe"\nversion = "0.1.0"\nrequires-python = ">=3.11"\ndependencies = ["idna>=3.0", "typing-extensions"]\n' > pyproject.toml
uv lock && cp uv.lock "$S/uv_lock_readback.lock"
uv sync && uv run --with pip python -m pip list --format json > "$S/pip_list.json"
```

- [ ] **Step 1: Write the tests** (they pass at once if the parsers are right; mutation-check each by breaking one line of the parser): `go.parse_modules` on the recording gives three paths: a plain record with a `Version`, one with a `Replace` object holding `Path` and `Version`, one with an `Error`; `go._verify` over it (stubbed `_run`) gives `applied`, `replaced` and `not installed` for three specs. `py.locked_versions` on the recorded lock holds `idna` and `typing-extensions`, and gives the same answer with `py.tomllib` patched to `None`. `py.listed_versions` on the recording holds `idna`, with every name normalized.
- [ ] **Step 2:** `dependencies/requirements.json` gains, after `gh`: `{"name": "go", "required": false, "why": "bump's Go adapter reads `go list -m -json=<fields>`, which needs Go 1.19 or later; an older toolchain fails closed (every Go spec is reported 'installed versions unreadable')", "probe": ["go", "version"], "version_pattern": "go(\\d+\\.\\d+)", "min_version": "1.19", "install": {"macos": "brew install go", "docs": "https://go.dev/doc/install"}}`. Run `uv run pytest tests/test_env_check.py -q` and `bash scripts/verify-marketplace.sh`. (`CLAUDE.md` derived-artifact item 7.)
- [ ] **Step 3:** In the 12-06 spec, after the uv bullet at `:83-86`, add one dated line: "Update 2026-12-07: the exact pin was reversed at the #162 branch review; uv is given the name alone (`python.py:459-462`) and a capped target is reported `below target`." Change nothing else in that file.
- [ ] **Step 4: Commit** (`test(dependencies): readback parsers read recorded go list, pip list and uv.lock output; Go 1.19 is declared (#167)`). No `Closes`: #167 stays open until Task 30.
- [ ] **Step 5: Land** batch 3. At landing the controller posts on #172 (Task 12's comparison).

---

## Batch 4: the `.local/` rule (branch `fix/local-dir-worktree-rule`)

### Task 18: the rule in every reader, together (#179)

**Files:** Modify `scripts/runfiles.py:676-689` and regenerate `{dependencies,discover,localization,report,test-api-fuzzing,test-api-workflows,test-integration}/scripts/runfiles.py`; `environment/scripts/env_check.py:346-401`; `issues/scripts/refresh_gh_projects.py:94-119`, `:244-250`; `session/scripts/repo-state.sh:230-238`, `:264-277`; the snippet block in `issues/skills/create-issue/SKILL.md`, `test-ui/skills/vrt/SKILL.md`, `test-api-workflows/skills/init/SKILL.md`, `test-api-workflows/skills/api-workflows/SKILL.md`, `test-api-workflows/skills/arazzo/SKILL.md`. Test `tests/local_dir_fixtures.py`, `tests/test_local_dir_rule.py`, `tests/test_session_scripts.py` (the `repo-state.sh` self-test, if it pins the bare case).

This is one commit: the conformance test compares every reader with the resolver, so a commit that changes only some of them is red.

- [ ] **Step 1: Extend the fixture** (`tests/local_dir_fixtures.py`). Add to `build`:
  - `submodule`: a super-repository with a submodule `s` (`git -c protocol.file.allow=always submodule add`), and `super/.git/modules/.local/<marker>` planted; `submodule-worktree`: `git -C super/s worktree add`.
  - `separate-git-dir`: `git init --separate-git-dir <base>/sepgit/store <base>/sep`, one commit, and `sepgit/.local/<marker>` planted; `separate-git-dir-worktree`.
  - `dotgit-bare-worktree`: `git clone --bare seed <base>/dotbare/.git`, `dotbare/.local/<marker>`, a detached worktree; it falls back, like `bare-worktree`.
  - `bare-worktreeconfig-worktree`: a bare clone at `<base>/bare3/repo.git` with `git config extensions.worktreeConfig true`, `git config --unset core.bare`, `git config --worktree core.bare true`, then a detached worktree, and `bare3/.local/<marker>`; it falls back.
  - `bare-worktree` is not touched (Human decision 5a): same layout, same `holders`, still the fallback.
  - `Case` gains `planted: tuple[Path, ...]`: directories that hold the marker and must never be answered.
- [ ] **Step 2: Write the failing tests** (`tests/test_local_dir_rule.py`): add the six names to `CASE_NAMES`; `test_the_fixture_is_what_it_claims` pins by hand: the four submodule and separate-git-dir cases answer `<cwd>/.local`; `bare-worktree` answers `bare/.local` (as today), `dotgit-bare-worktree` answers `dotbare/.local`, `bare-worktreeconfig-worktree` answers `bare3/.local`. For every reader and case, `READERS[reader](...) not in case.planted`. `_repo_state` additionally asserts no `LOCAL=` line names a planted directory. Replace `SNIPPET` with the block in the spec's batch 4 section (byte for byte).
- [ ] **Step 3: Run** `uv run pytest tests/test_local_dir_rule.py -q`; expect the four submodule and separate-git-dir cases to fail for every reader (each answers the planted directory today) and the snippet comparison to fail; `bare-worktree` and the two new bare cases pass before and after, and pin Human decision 5a.
- [ ] **Step 4: Implement the resolver** (`local_dir`, the four numbered steps of the spec's rule; the bare test is `_git(project, "--git-dir", common, "rev-parse", "--is-bare-repository") == "true"`, with the resolver's own `_git` helper (`:283-288`), so a failure counts as not bare; the refusal raises `RunFilesError`), then `uv run scripts/gen_runfiles.py`, then `uv run pytest tests/test_local_dir_rule.py -q -k resolver`.
- [ ] **Step 5: Implement `env_check.py`:** `_git_top_level` returns the top level only when `--is-inside-work-tree` prints `true`; a new `_no_work_tree()` is true when that fails and `--git-dir` succeeds; `evaluate_config` gives the detail `no work tree here (inside .git/ or a bare repository); run from a checkout` in that state; `_local_dir` applies the conditions of step 3 (the git dir and the common dir differ; the common dir is named `.git` or `git --git-dir=<common dir> rev-parse --is-bare-repository` prints `true`; the parent's `.local` is a directory), each git call with `GIT_TIMEOUT`; any failure keeps the top level's `.local`. `-k env_check`.
- [ ] **Step 6: Implement `refresh_gh_projects.py`** the same way; on no work tree it prints the message under `--verbose` and returns 0. `-k refresher`.
- [ ] **Step 7: Implement `repo-state.sh`:** `main` checks `git rev-parse --is-inside-work-tree` first (not `true` and `--git-dir` succeeds: the message on stderr, exit 2; no repository: today's message, exit 2); `MAIN_ROOT` is set to the parent of the common dir only when the git dir differs from the common dir and the common dir either ends `/.git` or is a bare repository (`git --git-dir="$common" rev-parse --is-bare-repository` prints `true`); otherwise it is `ROOT`. The comment "a bare repository's worktree too" stays true, and a self-test case that builds a bare worktree keeps its expectation; add self-test cases for a submodule and a separate git dir with a `state-checks.sh` planted beside the common dir, which must not run. `-k repo_state`; `bash session/scripts/repo-state.sh --self-test`; `shellcheck session/scripts/repo-state.sh`.
- [ ] **Step 8: Replace the snippet** in the five `SKILL.md` files (the `(`...`)` block keeps its `cd` line and its `printf` line where it has them; `tests/test_local_dir_rule.py:243-280` pins the whole block), and add beside each block: "If the lookup exits non-zero, stop and show its message." `-k "snippet or shipped or identical"`.
- [ ] **Step 9: Run** `uv run pytest tests/test_local_dir_rule.py tests/test_session_scripts.py tests/test_env_check.py tests/test_runfiles_copies.py -q`, `uv run scripts/gen_runfiles.py --check`, `uv run scripts/gen_codex_manifests.py --check`, ruff. `rg -n 'git-common-dir' . -g '!docs/**' -g '!tests/**' -g '!*/scripts/runfiles.py'` and account for every hit in the report (the `HANDOFF.md` lookups in `session/skills/go/SKILL.md`, `session/skills/handoff/SKILL.md` and `session/scripts/handoff-hint.sh` are listed, not changed).
- [ ] **Step 10: Commit** (`fix: .local falls back to the main checkout only from a real linked worktree, in every reader (#179)`).

### Task 19: widen the conformance matrix (#180)

**Files:** `tests/local_dir_fixtures.py`, `tests/test_local_dir_rule.py`. No reader changes are expected; if a reader fails a new case, fix the reader in this task and say so.

- [ ] **Step 1: Add cases.** `plain` (the repository the fixture builds as `other`, cwd its top level). For every case with a work tree, a twin `<name>-subdir` whose cwd is `sub/dir` inside it (create the directory; `main-subdir` and `worktree-subdir` exist and keep their names). `CASE_NAMES` is derived from the built dictionary and pinned by count.
- [ ] **Step 2: Add the refusal table.** `local_dir_fixtures.refusals(base) -> dict[str, Path]`: `main/.git`, `main/.git/objects`, `bare/repo.git`, `super/.git/modules/s`. One parametrized test per reader:
  - resolver: `RunFilesError` whose message contains `no work tree`;
  - snippet and each shipped block: exit 1, the message on stderr, nothing on stdout;
  - `env_check`: the finding's detail starts `no work tree here`;
  - refresher: exit 0, `--verbose` stderr contains `no work tree`, and no file is created anywhere under the cwd;
  - `repo-state.sh`: exit 2, stderr contains `no work tree`.
  Keep `test_the_snippet_outside_a_repository_names_the_working_directory` and add its resolver twin (`local_dir(tmp_path, "") == tmp_path / ".local"`).
- [ ] **Step 3: Widen the phrase test** (`:314-324`): parametrize over `SNIPPET_FILES + PHRASE_FILES`; the loose pattern becomes the six phrasings in the spec; a paragraph that matches and contains `.local` must hold `PHRASE` or the snippet lead-in (`When a linked worktree has none`). Mutation check: remove the phrase from one paragraph of `test-api-fuzzing/skills/init/SKILL.md`, see the test fail, restore. If a real paragraph fails, fix the prose (and run `gen_codex_manifests.py --check`).
- [ ] **Step 4: Run** `uv run pytest tests/test_local_dir_rule.py -q` and ruff; **commit** (`test: the .local conformance matrix covers subdirectories, a plain repository and the no-work-tree refusals (#180)`).

### Task 20: Documents; land batch 4

**Files:** `docs/adr/0004-one-run-id-scheme-for-file-handling.md` (new section "#179 addendum (2026-12-07)"), `docs/ARCHITECTURE.md:331`, `README.md:136`, `:140`, `:169`, `:251`, `:256`, `session/skills/go/SKILL.md:37`, `environment/skills/check/SKILL.md` (where it describes the repo-scope lookup), `environment/references/requirements.schema.json` (only if its description states the old rule). Test: the docs tests that pin these lines (`rg -n 'linked worktree' tests`).

- [ ] **Step 1:** Write the ADR addendum: Human decisions 5 and 5a verbatim, labeled as Eric's; the four-step rule; that the bare-repository fallback #161 pinned is kept and a submodule and a separate git dir never fall back; what remains (a separate git dir named `.git`); the agent calls that apply it (how a bare common dir is recognized among them).
- [ ] **Step 2:** Edit the other documents: the fallback is "from a linked worktree of a normal checkout or of a bare repository"; a submodule and a separate git dir use their own top level; with no work tree the lookup refuses. `docs/ARCHITECTURE.md` changes one table cell; the Mermaid graph does not change.
- [ ] **Step 3:** `uv run scripts/gen_codex_manifests.py --check`; the pinning tests; ruff.
- [ ] **Step 4: Land.** Final commit: `docs: the .local rule after #179 (ADR 0004 addendum)` with `Closes #179`, `Closes #180`. At landing the controller files one follow-up issue: "session: the HANDOFF.md lookup takes the parent of the common git dir (same pattern as #179)" naming the three files.

---

## Batch 5: fuzzing leftovers (branch `fix/cats-leftovers`)

### Task 21: read-only opens are immutable only for a finished run (#181)

**Files:** Modify `test-api-fuzzing/scripts/catslib/results.py` (new `read_only_uri`; `:230`), `catslib/report.py:37`, `catslib/classify.py:156`, `test-api-fuzzing/scripts/cats_tool.py:163`. Test `tests/test_cats_results.py`, `tests/test_cats_report.py`, `tests/test_cats_classify.py`, `tests/test_cats_tool.py`.

**Interface:** `results.read_only_uri(db: Path) -> str`: `<resolved file URI>?mode=ro`, plus `&immutable=1` only under the three conditions of the spec's #181 section. It never raises for a missing file (the caller's `sqlite3.connect` reports that).

- [ ] **Step 1: Write the failing tests.**
  - `tests/test_cats_results.py`: a helper builds a WAL database with `run_meta` (the `cats_fixtures` helpers, or `PRAGMA journal_mode=WAL` by hand), closed cleanly. `read_only_uri` ends `&immutable=1` for a finished one with no marker; has no `immutable` when the marker exists, when `finished_at` is NULL, when a non-empty `-wal` sits beside it (hold a second connection open with a committed row), for a name that is no run database, and for `latest.db` pointing at an unfinished run. Through `latest.db` pointing at a finished run it is immutable.
  - One test per reader (`results.resolve` with a run id for `_check_run_meta`, `report.summary`, `cats_tool.open_results_db`, `classify_db(..., dry_run=True)`): on the finished, cleanly closed database the directory listing before and after is identical: no `-wal`, no `-shm`. Each fails today.
  - `test_a_reader_of_an_unfinished_run_sees_the_wal`: a writer connection holds a committed, un-checkpointed row; `open_results_db` reads it.
- [ ] **Step 2: Run** the four files; expect the reader tests to fail.
- [ ] **Step 3: Implement.** The four call sites use `results.read_only_uri`; `results.finished` keeps its own immutable open. `rg -n 'mode=ro' test-api-fuzzing` must then show only `read_only_uri` and `finished`.
- [ ] **Step 4: Run** every `tests/test_cats_*.py` file and ruff; **commit** (`fix(test-api-fuzzing): readers of a finished run open it immutable and leave no WAL sidecars (#181)`).

### Task 22: a later prune removes orphan sidecars and reports (#182)

**Files:** Modify `catslib/runner.py` (new `prune_leftovers` after `prune_orphan_reports`, `:831-872`; the call at `:1217`), `cats_tool.py:432-440`. Test `tests/test_cats_prune.py`.

- [ ] **Step 1: Write the failing tests** (`os.utime` sets ages; `now` is passed in):
  - `-wal` and `-shm` named for a run database that does not exist, 25 hours old: both removed, both returned.
  - the same, one hour old: kept.
  - sidecars beside an existing database, any age: kept.
  - a symlink named like an orphan sidecar: kept; a directory named like one: kept.
  - `cats-report.<id>.html` with no database and no raw report directory, 25 hours old: removed; with a raw report directory: kept (that is `prune_orphan_reports`' case); one hour old: kept.
  - legacy names (`cats-results-<YYYYMMDDTHHMMSSZ>.db-wal`) follow the same rule.
  - `dry_run=True` returns the same list and removes nothing.
  - a second call returns `[]`; an `unlink` that raises is logged and skipped.
  - integration: `prune_run_dbs` patched to die after the database unlink (raise from the first sidecar unlink), then with the clock moved 25 hours a `cats_tool.py prune` leaves no file of that run. Fails today.
- [ ] **Step 2: Run** `uv run pytest tests/test_cats_prune.py -q`; expect failures.
- [ ] **Step 3: Implement** as the spec's #182 section says: `lstat`, regular files only, `runfiles.KEEP_SECONDS`, never raises. Call it beside `prune_orphan_reports` at both sites; in `cats_tool.py prune` list what it removed under a line of its own, not in the database count.
- [ ] **Step 4: Run** the file, `tests/test_cats_tool.py`, `tests/test_cats_runner.py` and ruff; **commit** (`fix(test-api-fuzzing): prune removes sidecars and HTML reports a killed prune orphaned (#182)`).

### Task 23: a liveness lock lets the sweep remove a dead run's headers at once (#164)

**Files:** Modify `catslib/runner.py` (`sweep_stale_headers` `:912-945`, `_execute_marked` `:1078-1131`). Test `tests/test_cats_runner.py`, `tests/test_cats_run_files.py`, `tests/cats_fixtures.py` (a lock-holder helper).

**Interfaces (`runner.py`):**
- `LOCK_NAME = "cats-run.lock"`.
- `_hold_run_lock(scratch: Path) -> int | None`: opens `scratch / LOCK_NAME` with `O_CREAT | O_RDWR | O_NOFOLLOW`, mode `0o600`, sets it inheritable, takes `fcntl.flock(fd, fcntl.LOCK_EX)` and returns the descriptor; returns `None` (after a warning that names the path) when `fcntl` cannot be imported or `flock` raises `OSError`. Amendment 2026-12-07 (batch 5 review): the lock is `LOCK_EX | LOCK_NB`; a failed lock (including busy) warns and returns `None`, the sweep falls back to the age rule, and a lock file this call created is unlinked on that failure.
- `_run_is_dead(scratch: Path) -> bool | None`: `True` when `LOCK_EX | LOCK_NB` on that file is granted (released again at once), `False` on `BlockingIOError`, `None` when the file is missing, is not a regular file, or anything else fails.

- [ ] **Step 1: Write the harness and its own tests.** `cats_fixtures.hold_lock(path) -> subprocess.Popen`: a child (`sys.executable -c ...`) that opens the file, takes `flock`, prints `locked` and waits on stdin. Tests of the helper: it prints `locked`; while it lives `_run_is_dead` is `False`; after `kill()` and `wait()` it is `True`; the helper is always reaped in a `finally`.
- [ ] **Step 2: Write the failing tests.**
  - sweep: a leftover `cats-headers.yml` whose run has a free lock file and files changed one minute ago is removed (today kept); one whose lock a `hold_lock` child holds is kept even when everything is 25 hours old; one with no lock file is kept at one hour and removed at 25 hours (the #159 rule, unchanged); a lock file that is a symlink counts as no lock file; the lock file itself is never removed by the sweep.
  - execute: with a fake CATS (`tests/cats_fixtures.py` builds one) that calls `_run_is_dead` on its working directory and writes the answer to a file, the answer is `False` (the lock is held while CATS runs, and the child inherited it); after `execute` returns `_run_is_dead` is `True`; the lock file's mode is `0o600`; `write_headers_file` runs after the lock is taken (record the order by patching both).
  - a second run started while the first holds its lock sweeps nothing of the first.
  - with `fcntl` patched away the sweep falls back to the 24-hour rule and `execute` still runs.
- [ ] **Step 3: Run** `uv run pytest tests/test_cats_runner.py tests/test_cats_run_files.py -q`; expect failures.
- [ ] **Step 4: Implement.** In `_execute_marked` take the lock right after `scratch = runfiles.scratch(run, "run")`; pass `pass_fds=(fd,)` to the `subprocess.run` at `:1095` when there is one; in the `finally`, unlink the headers file first, then close the descriptor. In `sweep_stale_headers` ask `_run_is_dead(directory)` once per directory that has a `cats-headers*` regular file: `True` removes them, `False` keeps them, `None` asks `results.may_be_running` as today. The lock file's name does not start with `cats-headers`, so the name match skips it.
- [ ] **Step 5: Run** every `tests/test_cats_*.py` file and ruff; **commit** (`fix(test-api-fuzzing): a run holds a liveness lock, so the next run removes a killed run's headers file at once (#164)`).

### Task 24: Documents; land batch 5

**Files:** `test-api-fuzzing/skills/run/SKILL.md` (`:160-166`, `:186-192`), `test-api-fuzzing/skills/report/SKILL.md:16-19`, `docs/ARCHITECTURE.md:330` (only if it describes the sweep or "last change"), `README.md` (the fuzzing section, if it states the 24-hour headers rule). Test `tests/test_cats_leftovers_docs.py`, `tests/test_cats_retention_docs.py`.

- [ ] **Step 1: Write the failing prose tests:** `run/SKILL.md` says the headers of an earlier run are removed at the next start as soon as that run is no longer alive (it holds a lock while it runs), and that the 24-hour rule applies only to a run without a lock; it says an unfinished run is kept for 24 hours after its last change "or its last read" and that a finished run's readers leave no sidecars; it says a prune also removes sidecars and an HTML report left without a database once they are 24 hours old. `report/SKILL.md` carries the "or its last read" wording. Update `tests/test_cats_leftovers_docs.py:13-24`, which pins the old sentences.
- [ ] **Step 2: Edit the documents.** Keep each file's wrap width (`tests/test_report_skills.py:150-155` pins some).
- [ ] **Step 3:** `uv run scripts/gen_codex_manifests.py --check`; the two docs tests; ruff.
- [ ] **Step 4: Land.** Final commit: `docs(test-api-fuzzing): the liveness lock, immutable reads and leftover cleanup` with `Closes #181`, `Closes #182`, `Closes #164`.

---

## Batch 6: resolver and structure-test minors (branch `chore/runfiles-structure-minors`)

### Task 25: resolver items (#184)

**Files:** Modify `scripts/runfiles.py` (`_record_plugin` `:542-556`; docstrings of `_manifest_of` `:1102-1104` and `prune` `:1164-1168`) and regenerate the seven copies. Test `tests/test_runfiles_lifecycle.py`, `tests/test_runfiles_core.py`.

- [ ] **Step 1: Write the tests.**
  - Fails before: with `os.link` patched to raise `OSError(errno.ENOTSUP, ...)`, a pre-made `.claim-plugin.<plugin>.<run_id>.json` and `time.sleep` patched to write the record and remove the claim on its first call, `runfiles.load_run(run_id, script=<a plugin script>)` returns without error.
  - A claim that stays: `RunFilesError` whose message contains `was still claimed after` and the claim's path; `time.sleep` was called exactly five times.
  - Pin (mutation: delete the `_refuse_root_inside(base, target)` call at `:663`): a run opened under a root outside the target, then `load_run(run_id, root=<a symlink inside the target that points at that root>)` raises `lies inside the target`.
  - Pin (mutation: change `except FileNotFoundError` at `:1150` to `except OSError`): `shutil.rmtree` patched to raise `PermissionError`; `prune` returns one failure naming the path and `rmtree` was called once.
  - `test_a_manifest_whose_layout_is_true_is_never_pruned` (`tests/test_runfiles_lifecycle.py:1432`) is parametrized over `True` and `1.0` and renamed `..._is_not_the_integer_one_...`.
- [ ] **Step 2: Run** `uv run pytest tests/test_runfiles_lifecycle.py tests/test_runfiles_core.py -q`; expect the first to fail.
- [ ] **Step 3: Implement** `_record_plugin`'s wait (five tries, `time.sleep(0.02)`; Python 3.9 syntax); add to both docstrings: "A manifest whose `layout` is `true` or `1.0` is another layout: it is never reclaimed, by design (#184)." Then `uv run scripts/gen_runfiles.py`.
- [ ] **Step 4: Run** the two files, `tests/test_runfiles_copies.py`, `tests/test_runfiles_python_floor.py`, `uv run scripts/gen_runfiles.py --check`, ruff; **commit** (`fix(runfiles): a concurrent plugin record on a file system without hard links is not an error; pins for load_run, the prune retry and foreign layouts (#184)`).

### Task 26: `gen_runfiles.py` staging (#184)

**Files:** Modify `scripts/gen_runfiles.py:1-46`. Test `tests/test_runfiles_copies.py`.

- [ ] **Step 1: Write the failing tests.**
  - `test_concurrent_generators_all_succeed`: copy the canonical resolver and the seven `scripts/` directories into `tmp_path`, make every copy stale, start eight processes at once (`subprocess.Popen([sys.executable, <scripts/gen_runfiles.py>, "--repo", <tmp>])`; the script is stdlib-only, so no `uv run` inside the test), repeat the round ten times: every process exits 0, every copy equals the canonical bytes, no `.staging` file is left. Confirm it fails on today's script in at least one of ten rounds; if it does not, raise the process count and say what was needed.
  - `test_a_fresh_foreign_staging_file_is_left_alone` (a `.runfiles.py.abc123.staging` one second old survives a run); `test_an_old_staging_file_is_removed` (the same file, and the old fixed `.runfiles.py.staging`, two minutes old, are gone after a run that writes that copy); update the existing leftover test at `:226`.
  - the mode of an existing copy is kept.
- [ ] **Step 2: Run** `uv run pytest tests/test_runfiles_copies.py -q`; expect failures.
- [ ] **Step 3: Implement.** The staged name is `.{target.name}.{secrets.token_hex(4)}.staging`; before writing, each sibling matching `.{target.name}*.staging` older than 60 seconds is unlinked (`missing_ok=True`); the module docstring and `_write_atomically`'s say: per-process staging names, the 60-second rule, and that concurrent generators end with byte-identical copies.
- [ ] **Step 4: Run** the file, `uv run scripts/gen_runfiles.py --check`, ruff; **commit** (`fix(runfiles): concurrent gen_runfiles runs do not collide on a staging file (#184)`) with `Closes #184`.

### Task 27: consumer completeness sees every user of the resolver (#183)

**Files:** Modify `tests/runfiles_structure.py` (`imports_runfiles` `:86-94`, `subparser_names` `:97-106`, `plugin_scripts` `:157-159`), `tests/test_runfiles_pipeline.py:699-911`, `tests/test_runfiles_structure.py` (helper tests).

- [ ] **Step 1: Write failing helper tests** in `tests/test_runfiles_structure.py`, each on sources written to `tmp_path`:
  - `uses_runfiles` is true for `import runfiles`; `from runfiles import x`; `importlib.import_module("runfiles")`; `__import__("runfiles")`; `from . import runfiles`; `from .runfiles import x`; a script that imports a sibling module `helper.py` which imports runfiles; a script that imports `pkg.mod` where `pkg/mod.py` imports runfiles; a `.sh` containing `runfiles.py`. It is false for a script that only mentions `runfiles` in a string or a comment, and it ends on an import cycle.
  - `subparser_names` raises `ValueError` containing the file name and line for `sub.add_parser(NAME)`.
  - Two scripts named `tool.py` in two plugin directories stay two entries in whatever the completeness test builds.
- [ ] **Step 2: Run** `uv run pytest tests/test_runfiles_structure.py -q`; expect failures.
- [ ] **Step 3: Implement the helpers,** then re-key `tests/test_runfiles_pipeline.py`: `NO_RUN_FILE_READS`, `READER_SOURCES`, `entry`, `consumers` on repository-relative paths; `lib_dirs` becomes `LIBRARY_MODULES = {"<repo-relative module path>": "<owner script and why>"}` listing every library module that uses runfiles today (`rg -ln 'runfiles' {discover,test-api-fuzzing,dependencies}/scripts/*lib`); scan `scripts/` as well as the plugin directories, with `scripts/runfiles.py` and the generators exempt by name with a reason.
- [ ] **Step 4: Run** `uv run pytest tests/test_runfiles_pipeline.py -q`. Every script the wider detection newly reports is read, then put in `CONSUMERS` (with the keys it reads) or `NO_RUN_FILE_READS` (with what it does instead); list each in the report with the line that proves the classification.
- [ ] **Step 5: Mutation checks:** add a throwaway module under `test-api-fuzzing/scripts/catslib/` that imports runfiles and see the test fail; remove it. Run the three files and ruff; **commit** (`test: the consumer completeness check follows indirect and dynamic uses of the resolver (#183)`).

### Task 28: the depscan prose rule (#183)

**Files:** Modify `tests/test_runfiles_structure.py:323-348` and its tests at `:351-380`.

- [ ] **Step 1: Write the failing tests:** `bare_depscan_mentions("Resolve it with `runfiles.py path`, e.g. depscan.json.")` is empty (today "e.g." ends the sentence and the mention is flagged); the same for `i.e.`, `etc.` and `vs.`; a stray backtick in an earlier sentence (`"A stray ` here. Run `runfiles.py path depscan.json` now."`) does not flag the later, correctly ticked mention, and does not excuse a bare one (`"A stray ` here. Read depscan.json now."` is still flagged); a fenced code block's triple backticks are not span delimiters.
- [ ] **Step 2: Run** the file; expect failures.
- [ ] **Step 3: Implement.** `_SENTENCE_END` gains a lookbehind that refuses `e.g`, `i.e`, `etc`, `vs` before the period; backtick spans are paired inside `text[lo:hi]` of the mention's own sentence, after triple backticks are replaced by spaces.
- [ ] **Step 4: Run** `uv run pytest tests/test_runfiles_structure.py tests/test_runfiles_skills.py -q` and ruff; **commit** (`test: the depscan prose rule reads abbreviations and stray backticks correctly (#183)`) with `Closes #183`.

### Task 29: test hygiene from the #157 review (#167)

**Files:** `tests/test_run_report_whole.py:372-422`, `tests/test_report_skills.py:158-179`, `tests/test_contract_refs.py:12-13`, `:439`, `tests/test_run_report_inputs.py:575-592`, `tests/run_report_fixtures.py:213-217`.

- [ ] **Step 1:** `_check_raw_controls` returns `(checked, derived, bare)`, `bare` counting controls whose pointer is `/cells`; `test_every_raw_control_points_at_its_record_when_a_persona_has_no_cells` asserts `bare == 1`; the full-fixture test asserts `bare == 0`. Mutation check: make the `/cells` branch `continue` before counting, see the test fail, revert.
- [ ] **Step 2:** `too_long`'s usage pattern becomes `r"/[a-z0-9-]+:[a-z0-9-]+(?=\s|$)"`; `test_the_width_exemption_is_narrow` gains a line `    /report:projectx-not-a-skill{pad}` with no space before the padding that must be reported; `test_skill_prose_lines_fit_their_wrap_width` reports `f"{name}:{n} ({len(lines[n - 1])})"`.
- [ ] **Step 3:** Remove both `sys.path.insert` lines that add `tests` in `tests/test_contract_refs.py` (`:13`, `:439`); keep the `discover/scripts` insert. Run that file alone and in the full collection.
- [ ] **Step 4:** Add two rows to the parametrization at `tests/test_run_report_inputs.py:575-583`, built with only one key in `loaded`: only `synthesis-exposure`, only `synthesis`; both expect `[]`. Mutation check: change `and` to `or` at `report/scripts/runreport/inputs.py:450`, see them fail, revert.
- [ ] **Step 5:** The `render_edited` docstring names `summaries` ("the summaries file to load, validated as the CLI does").
- [ ] **Step 6: Run** the five files and ruff; **commit** (`test: deferred test hygiene from the #157 review (#167)`).

### Task 30: bundled paths carry the plugin root; land batch 6 (#167)

**Files:** Modify `discover/skills/{access-matrix,config,journeys,network,package,personas,security,service,stack,topology}/SKILL.md`, `test-integration/skills/{conventions,state}/SKILL.md`. Test `tests/test_plugin_structure.py`.

- [ ] **Step 1: Write the failing test** `test_a_bundled_path_carries_the_plugin_root_or_is_a_listed_passing_mention`: for every tracked `SKILL.md`, every match of `(?<![A-Za-z0-9_./${}-])((?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]+)` that names an existing file under that skill's plugin directory and is not directly preceded by `${CLAUDE_PLUGIN_ROOT}/` is counted per `(skill file, path)`. The counts must equal `PASSING_MENTIONS`, a table with a reason per key, holding exactly the fourteen mentions the spec lists as staying (`environment/skills/check/SKILL.md` × `scripts/env_check.py`: 2; `issues/skills/backlog/SKILL.md` × `scripts/gh-issues.py`: 1; `localization/skills/analyze/SKILL.md` × `scripts/check-i18n.py`: 3; `localization/skills/backfill/SKILL.md` × `scripts/find_duplicate_localizations.py`: 1 and × `scripts/check-i18n.py`: 2; `localization/skills/coverage/SKILL.md` × `scripts/check-i18n.py`: 3; `session/skills/go/SKILL.md` and `session/skills/handoff/SKILL.md` × `scripts/repo-state.sh`: 1 each). An unlisted mention, a listed one that is gone and a moved count each fail with the file and path.
- [ ] **Step 2: Run** `uv run pytest tests/test_plugin_structure.py -q`; expect it to fail naming the fifteen `discover` and `test-integration` mentions.
- [ ] **Step 3: Edit the fifteen lines** (spec, batch 6, "Plugin root"): `references/<file>` becomes `${CLAUDE_PLUGIN_ROOT}/references/<file>` inside the same backticks. Re-wrap the paragraph where a wrap-width test covers the file (`rg -n 'WRAPPED|wrap' tests/test_*skill*.py tests/test_report_skills.py`), and keep every existing `${CLAUDE_PLUGIN_ROOT}` reference test green (`tests/test_dependency_model_coupling.py`, `tests/test_itest_coupling.py`, `tests/test_plugin_structure.py:14`).
- [ ] **Step 4:** `uv run scripts/gen_codex_manifests.py --check`; `uv run pytest tests/test_plugin_structure.py tests/test_itest_coupling.py tests/test_dependency_model_coupling.py -q`; ruff.
- [ ] **Step 5: Land.** Final commit: `fix(discover,test-integration): bundled reference files are named under the plugin root; a structure test pins the rule (#167)` with `Closes #167`. The controller's closing comment on #167 lists: the fourteen passing mentions that stay; the versions `classify_bump` and `release_key` still read as equal (Task 10, Task 16); and the observation that `dependencies/requirements.json` declares none of npm, pnpm, pip-audit or govulncheck.

---

## Batch 7: session idle-handoff, Codex adapter (branch `chore/125-idle-handoff-codex`)

### Task 31: robustness (#125)

**Files:** Modify `session/scripts/idle-handoff.sh` (`do_arm` `:209-333`, `do_cancel` `:335-356`, `main` `:605-637`, the header comment `:1-25`). Test `tests/test_session_scripts.py` (the Codex tests from `:769`).

- [ ] **Step 1: Write the failing tests** (use `codex_env` and `fake_codex` as they are; Task 32 changes them):
  - `test_codex_queue_timeout_backs_out`: a fake `codex` that sleeps 30 s, `SESSION_IDLE_QUEUE_TIMEOUT=1`: the hook returns within 5 s with exit 0 and no output; `fired` and `delivered` are absent.
  - `test_codex_typed_prompt_after_delivery_clears_fired`: after a delivery (fresh `delivered`), `cancel --harness codex` with `{"prompt": "typed"}` removes `fired` (today kept); with `{"prompt": self.wake_text(5)}` it keeps `fired` (the existing `test_codex_cancel_after_delivery_keeps_fired`, `:1002`, stays green).
  - `test_claude_cancel_after_delivery_is_unchanged`: `--harness claude`, fresh `delivered`, a typed prompt: `fired` is kept, as today.
  - `test_codex_no_queue_when_pid_was_reused`: a fake `ps` (the `ps_marker` mechanism of `codex_env`, extended to `lstart=`) answers a different start time once the marker exists: nothing is queued, `fired` and `delivered` are absent.
  - `test_codex_guard_runs_once_per_arm`: a counting fake `ps` sees `comm=` asked for the TUI lookup once per arm, not twice.
  - An invalid `SESSION_IDLE_QUEUE_TIMEOUT` (`abc`, empty) reads as 30.
- [ ] **Step 2: Run** `uv run pytest tests/test_session_scripts.py -q -k codex`; expect the new ones to fail.
- [ ] **Step 3: Implement** as the spec's batch 7 table says. `main` sets `CODEX_TUI=$(codex_tui_pid) || return 0` and `do_arm` reads it; `do_arm` stores `ps -o lstart= -p "$tui"` and compares it at the deadline with the liveness and `comm` checks; the queue call is `perl -e 'alarm shift; exec @ARGV' "$qt" codex queue --thread "$sid" --message "$text"`; `do_cancel` takes the harness and applies the wake-text rule for `codex` only. Update the header comment and the self-test cases that describe these paths.
- [ ] **Step 4: Run** the file, `bash session/scripts/idle-handoff.sh --self-test`, `shellcheck session/scripts/idle-handoff.sh`, ruff; **commit** (`fix(session): the Codex idle adapter bounds codex queue, tells a typed prompt from its wake turn, and detects a reused PID (#125)`).

### Task 32: tests (#125)

**Files:** `tests/test_session_scripts.py` (`codex_env` `:878-899`, `:937-946`), `session/scripts/idle-handoff.sh:566-580` (the self-test's dead-TUI case).

- [ ] **Step 1:** `codex_env` builds the PATH without filtering out whole directories: for each PATH directory that holds an executable `codex`, a scratch directory of symlinks to every other executable in it takes its place. A test of the helper: with a fake directory holding `codex`, `python3` and `perl`, the built PATH finds `python3` and `perl` and does not find that `codex`; with `with_codex=False` no `codex` is found at all.
- [ ] **Step 2:** `test_codex_no_queue_when_tui_dead` also asserts `armed` is absent.
- [ ] **Step 3:** New `test_codex_cancel_during_the_queue_call`: the fake `codex` appends to `queued`, touches `in-queue`, and waits (up to 10 s) for `release`; the test waits for `in-queue`, sends a typed `cancel`, touches `release`, and waits for the hook: `queued` has one call, `fired` is absent, `canceled-at` exists, exit 0, no output. New `test_codex_end_during_the_sleep`: `end` while the sleeper waits: the sleeper exits 0 with no output, nothing is queued, the state directory is gone.
- [ ] **Step 4:** In the self-test, replace the fixed `sleep 1` at `:579` with a poll (up to 5 s, 0.1 s steps) for `fired` to be absent, keeping the final assertion.
- [ ] **Step 5: Run** the file three times in a row (the new tests are timing tests; all three runs must pass), the self-test, shellcheck, ruff; **commit** (`test(session): Codex idle adapter tests for a cancel during queue, an end during the sleep, and a PATH that keeps its tools (#125)`) with `Closes #125`.

### Task 33: land batch 7

- [ ] **Step 1: Land** by the landing procedure, with the batch's extra checks (shellcheck and both self-tests). This task makes no commit of its own: `Closes #125` is on Task 32's commit. A fix that a check requires is a new commit, never an amend.
- [ ] **Step 2 (controller):** file the follow-up issue "session: the Codex idle adapter depends on hooks being children of the TUI; watch upstream for command hooks moving to the exec server" quoting the #125 bullet (`codex-rs/hooks/src/engine/command_runner.rs`, rust-v0.172.0) and its suggestion (a positive signal such as the parent's controlling TTY).
- [ ] **Step 3 (controller):** comment on #125: every bullet done with its task, except the upstream-tracking bullet (not implemented, moved to the follow-up issue) and the Claude adapter's same wake-turn window (left as it is; why is in the spec).

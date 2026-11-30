# Codex idle-handoff adapter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `--harness codex` mode to `session/scripts/idle-handoff.sh` so that an idle interactive Codex TUI is woken once, after 48 idle minutes, through `codex queue`, to run `session:handoff`.

**Architecture:** One script, two harness modes that share the arm/cancel/end state machine. The Codex mode swaps three pieces: the guard (the parent process is the Codex TUI), the timing source (no cache-bucket probe), and the delivery (`codex queue` after a TUI liveness check, in place of `asyncRewake` exit 2). Both harnesses load `session/hooks/hooks.json`, so each entry's guard rejects the other harness before it reads stdin.

**Tech Stack:** bash (macOS bash 3.2 compatible, as today), `ps`, perl/python3 as already used; Python `unittest` tests run with `uv run pytest`.

**Spec:** `docs/superpowers/specs/2026-11-30-codex-idle-adapter-design.md`

## Global Constraints

- Idle time: `SESSION_IDLE_TTL_1H` (default 3600) × `SESSION_IDLE_FACTOR` (default 0.8, capped at 0.9; since #123, 0.85), so 48 minutes by default.
- Delivery command: `codex queue --thread <session_id> --message <wake text>`, never `--resume`.
- Codex Stop hook entry: `"async": true`, `"timeout": 3000`, `"shell": "bash"`.
- Fails open: every path exits 0 and prints nothing. The Codex mode never exits 2 (that is Claude's `asyncRewake` signal).
- Guards reject before reading stdin.
- No plugin version bump (the user decides when).
- Exit criteria: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest -q`, `uv run scripts/gen_codex_manifests.py --check`, `bash scripts/verify-marketplace.sh`, plus `bash session/scripts/idle-handoff.sh --self-test` and `shellcheck session/scripts/idle-handoff.sh`.

## Review Focus

- The hook runs under a `sh -lc`/`zsh -lc` wrapper rather than directly under Codex (Codex runs hook commands through the shell): the TUI must still be found. Test: the parent is a shell whose parent is `codex`.
- The TUI exits while the sleeper waits, and its PID could be reused by an unrelated process: no queue. Test: the recorded PID is dead, or is alive but not named `codex`.
- `codex queue` fails or is not on PATH at the deadline: quiet back-out, `fired` removed so a later idle can fire. Test: a fake `codex` that exits 1, and an empty PATH.
- Under Claude Code, the Codex entries also run (`async` hook): they must exit at once. Test: the Codex guard rejects a non-codex parent even with `CLAUDE_*` set.
- `codex exec` (non-interactive) must never arm. Test: a parent whose arguments include the `exec` subcommand.

---

### Task 1: Codex guard and harness dispatch

**Files:**
- Modify: `session/scripts/idle-handoff.sh` (header comment, new `codex_tui_pid`, `main`, the self-test guard group)
- Test: `tests/test_session_scripts.py` (class `TestIdleHandoff`, new class `TestIdleHandoffCodexGuard` or new methods)

**Interfaces:**
- Produces: `codex_tui_pid` prints the PID of the Codex TUI and returns 0, or returns 1 and prints nothing. Rule: let `p=$PPID`. If the basename of `ps -o comm= -p $p` is `sh`, `bash`, `zsh` or `dash`, set `p` to that process's parent (one level only). Accept `p` when the basename of its `comm` is exactly `codex` and no word in `ps -o args= -p $p` equals `exec`.
- Produces: `main` accepts `--harness codex`, which runs `codex_tui_pid` (for arm, cancel and end) before stdin is read. `--harness claude` is unchanged. Any other harness value returns 0 quietly.
- Produces: a `harness` variable that `do_arm` can read, set to `claude` or `codex`.

- [ ] **Step 1: Write the failing tests.** Test fixture: a directory holding `codex` as a symlink to `/bin/bash` (verified on macOS: `ps -o comm=` reports the symlink path, whose basename is `codex`). Run the script through it with two commands, so bash does not exec, and the script's parent stays the fake TUI. Example: `[fakedir/codex, "-c", 'bash "$0" "$@"; exit $?', IDLE_SCRIPT, sub, "--harness", "codex"]`. Tests:
  - `test_codex_guard_accepts_codex_parent`: `cancel` under the fake parent creates `idle/s1/canceled-at`, rc 0, no output.
  - `test_codex_guard_accepts_shell_wrapped_parent`: fake `codex -c 'sh -c "bash script cancel --harness codex; exit \$?"; exit $?'`. Same assertions.
  - `test_codex_guard_rejects_exec`: the parent's arguments include `exec`, for example `[fakedir/codex, "-c", '...; exit $?', "exec"]`. Then `cancel` creates no state dir, rc 0, no output.
  - `test_codex_guard_rejects_non_codex_parent`: run directly from pytest with `CLAUDE_CODE_ENTRYPOINT=cli` and `CLAUDE_PID` set. arm, cancel and end with `--harness codex` create no state dir, rc 0, no output.
  - `test_claude_guard_rejects_codex_parent`: under the fake codex parent, `cancel --harness claude` with `CLAUDE_CODE_ENTRYPOINT=cli` and `CLAUDE_PID` set to pytest's PID creates no state dir.
  - `test_codex_open_stdin_does_not_block_rejections`: mirror `test_open_stdin_does_not_block_rejections` for `--harness codex` from a non-codex parent.
  - `test_codex_end_removes_state`: under the fake parent, `end` removes an existing `idle/s1`.
- [ ] **Step 2: Run them and confirm they fail.** Run `uv run pytest -q tests/test_session_scripts.py -k codex`. Expected: FAIL (`--harness codex` returns 0 without touching state).
- [ ] **Step 3: Implement `codex_tui_pid` and the dispatch in `main`.** Per the Interfaces block. Update the header comment's usage line to `--harness claude|codex`.
- [ ] **Step 4: Add the matching self-test cases.** Extend `selftest` group (g)/(h): `arm --harness codex` from a non-codex parent does nothing. One accept case through a symlinked fake `codex` in `$tmp`.
- [ ] **Step 5: Run the tests and the self-test.** Run `uv run pytest -q tests/test_session_scripts.py`, `bash session/scripts/idle-handoff.sh --self-test` and `shellcheck session/scripts/idle-handoff.sh`. Expected: all pass, self-test prints `ok`, shellcheck is silent.
- [ ] **Step 6: Commit.** Run `git add session/scripts/idle-handoff.sh tests/test_session_scripts.py docs/superpowers/specs/2026-11-30-codex-idle-adapter-design.md docs/superpowers/plans/2026-11-30-codex-idle-adapter.md` and commit `feat(session): Codex guard for idle-handoff (#118)`.

### Task 2: Codex arm: timing, activity and delivery

**Files:**
- Modify: `session/scripts/idle-handoff.sh` (`probe`, `transcript_active` call site, `do_arm`, header comment, self-test)
- Test: `tests/test_session_scripts.py`

**Interfaces:**
- Consumes: `codex_tui_pid` and `harness` from Task 1.
- Produces: `probe <json> <start> <canceled-at> <harness>`. With `codex`, it skips the cache-bucket scan and does not open the transcript. It prints `1h` (or `canceled`, by the same rule) and the transcript path when `session_id` and `transcript_path` are valid. Claude behavior is unchanged.
- Produces: in `do_arm` under codex, `tui` holds the TUI PID, recorded at arm time.

- [ ] **Step 1: Write the failing tests.** A second fake `codex` on PATH, a script that appends its arguments, one per line, to `$tmp/queued` and exits `${FAKE_CODEX_RC:-0}`, is separate from the fake TUI parent. The arm must run under the fake TUI parent, with `SESSION_IDLE_TTL_1H=3` and `SESSION_IDLE_SLICE=1`. Tests:
  - `test_codex_arm_queues_wake`: after the deadline, `queued` holds exactly `queue`, `--thread`, `s1`, `--message`, then the wake text. There is no `--resume`. `fired` and `delivered` exist, `armed` is gone, rc 0, and stdout and stderr are empty.
  - `test_codex_wake_text`: the message equals `Idle watchdog (session plugin): this session has been idle about N minutes. The user is away. Run the session:handoff skill now as an end-of-session handoff, including its go-quiet step. Do not start other work.` (N as computed today), and contains neither `Skill tool` nor `cache`.
  - `test_codex_arm_needs_no_cache_bucket`: a transcript with no usage entries (Codex rollout shape, for example `{"timestamp":..., "type":"event_msg"}`) still arms.
  - `test_codex_no_queue_when_tui_dead`: the fake TUI parent is killed after `armed` appears. No `queued` file, `fired` absent, rc 0, quiet.
  - `test_codex_no_queue_when_pid_not_codex`: simulated by `kill -0` succeeding on a non-codex PID. The builder picks a mechanism, for example a test-only env var naming the PID to check, honored only inside `--self-test`. Otherwise, cover this in the self-test with a stubbed `ps`. Expected: no queue.
  - `test_codex_queue_failure_backs_out`: `FAKE_CODEX_RC=1` leaves no `fired` and no `delivered`, rc 0, quiet. An empty PATH (no `codex`) gives the same.
  - `test_codex_no_queue_when_rollout_active`: the transcript's mtime is bumped past start + slack before the deadline. No queue.
  - `test_codex_cancel_after_delivery_keeps_fired`: after a delivery, `cancel` with `prompt` equal to the wake text keeps `fired`. A second arm then does nothing.
  - `test_codex_cancel_stops_sleeper`: cancel before the deadline. No queue.
- [ ] **Step 2: Run them and confirm they fail.** Run `uv run pytest -q tests/test_session_scripts.py -k codex`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** In `do_arm`, under codex:
  - Record `tui=$(codex_tui_pid)` before the transcript wait.
  - Pass `codex` to `probe`.
  - At the deadline, use `active_since` (mtime only) instead of `transcript_active`.
  - After the existing `fired` write and token re-check, confirm the TUI is alive (`kill -0 "$tui"`) and the basename of `ps -o comm= -p "$tui"` is `codex`. Otherwise remove `fired` and return.
  - Write `delivered`, then run `codex queue --thread "$sid" --message "$text"`, stdout and stderr to /dev/null. If it fails, remove `fired` and `delivered`, then return.
  - Remove `armed` and return 0 (no exit 2).
  - Claude's path is untouched.
- [ ] **Step 4: Add the self-test cases.** Fake TUI, fake `codex` on PATH: one delivery, and one dead-TUI back-out.
- [ ] **Step 5: Run the tests and the self-test.** Run `uv run pytest -q tests/test_session_scripts.py`, `bash session/scripts/idle-handoff.sh --self-test` and `shellcheck session/scripts/idle-handoff.sh`. Expected: all pass, `ok`, shellcheck silent.
- [ ] **Step 6: Commit.** Commit `feat(session): Codex idle-handoff delivery via codex queue (#118)`.

### Task 3: Hook entries and docs

**Files:**
- Modify: `session/hooks/hooks.json`, `README.md` (idle-trigger paragraph, about line 200), `docs/superpowers/specs/2026-11-29-idle-handoff-design.md` (one line in the 2026-11-30 amendment pointing to the adapter spec)
- Test: `tests/test_session_scripts.py::test_hooks_json_points_at_existing_script`

**Interfaces:**
- Consumes: the `--harness codex` CLI from Tasks 1 and 2.

- [ ] **Step 1: Update the test first.** In `expected`:
  - UserPromptSubmit: `apply-title.sh`, `cancel --harness claude`, `cancel --harness codex`.
  - Stop: `arm --harness claude`, `arm --harness codex`.
  - SessionEnd: `end --harness claude`, `end --harness codex`.
  
  Each event keeps one group, and the handlers are in that order. Assert the codex Stop handler has `async` true and `timeout` 3000 and no `asyncRewake`. The claude Stop handler keeps `asyncRewake` true and timeout 3300. Both SessionEnd handlers have timeout 5. Every UserPromptSubmit handler's timeout is at most 10.
- [ ] **Step 2: Run it and confirm it fails.** Run `uv run pytest -q tests/test_session_scripts.py -k hooks_json`. Expected: FAIL.
- [ ] **Step 3: Edit `session/hooks/hooks.json` to match.** The new commands are `bash "${CLAUDE_PLUGIN_ROOT}/scripts/idle-handoff.sh" <sub> --harness codex` with `"shell": "bash"`. cancel gets timeout 5.
- [ ] **Step 4: Update the README idle-trigger paragraph.** Codex: "on Codex 0.131+, an interactive TUI session is woken after the same 48 idle minutes through `codex queue`, once you trust the session plugin's hooks in the TUI ("Review hooks"); `codex exec` is never armed." Replace the "#118" sentence. Keep "does nothing ... under other harnesses" accurate (grok, agy).
- [ ] **Step 5: Run the full exit criteria** (Global Constraints). Expected: all pass.
- [ ] **Step 6: Commit.** Commit `feat(session): ship Codex idle-handoff hooks (#118)`.

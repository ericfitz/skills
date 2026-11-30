# Idle Handoff Trigger (phase 1: Claude Code) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When an interactive Claude Code session sits idle for 80% of its 1-hour prompt-cache TTL, wake it once and have it run an end-of-session `/session:handoff`.

**Architecture:** A harness-neutral bash script, `session/scripts/idle-handoff.sh`, has `arm`, `cancel` and `end` subcommands and per-session state under `$XDG_STATE_HOME`. The session plugin's `hooks.json` wires `arm` to `Stop` as an `asyncRewake` hook, which exits 2 to wake the session. `cancel` is wired to `UserPromptSubmit` and `end` to `SessionEnd`.

**Tech Stack:** bash 3.2 compatible (macOS `/bin/bash`), python3 for JSON and transcript parsing (as `apply-title.sh` does), pytest via `uv run`.

**Spec:** `docs/superpowers/specs/2026-11-29-idle-handoff-design.md`. Read it first. Its "Facts" section is the verified behavior this plan depends on.

## Global Constraints

- Hooks fail open: every path except a fire exits 0, prints nothing to stdout, and prints nothing to stderr.
- `session_id` must match `[A-Za-z0-9_-]+`, or the script does nothing.
- An unknown subcommand, an unknown `--harness` value, or a missing `--harness` value means do nothing and exit 0.
- Only `--harness claude` is implemented. Codex, grok and agy are issues #118, #119 and #120.
- State directory: `${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/idle/<session_id>/`. Files: `armed` (`<token> <deadline-epoch>`), `fired`, `cancelled-at` (epoch).
- Defaults, each overridable by env for tests and the live check:
  - `SESSION_IDLE_TTL_1H=3600` (TTL used when the 1h bucket is seen)
  - `SESSION_IDLE_FACTOR=0.8`
  - `SESSION_IDLE_SLICE=30` (seconds per sleep slice)
  - `SESSION_IDLE_TRANSCRIPT_WAIT=10` (seconds to retry the transcript read)
- The 5m bucket, or an unknown one, means do not arm.
- Harness guard for `arm --harness claude` (all must hold, otherwise exit 0 before any sleep): no `GROK_*` env var is set; `CLAUDE_CODE_ENTRYPOINT` is exactly `cli`; `$PPID` equals `$CLAUDE_PID`.
- Wake prompt, written to stderr on fire, followed by exit 2. `<idle>` and `<left>` are whole minutes, computed:
  `Idle watchdog (session plugin): this session has been idle about <idle> minutes and its prompt cache expires in about <left> minutes. The user is away. Invoke the session:handoff skill now (Skill tool) as an end-of-session handoff, including its go-quiet step. Do not start other work.`
- No plugin version bump (project rule). Plugin files must not match `tests/test_session_scripts.py` `PRIVATE` (no `/Users`, no personal names).
- Exit criteria (every task that claims done): `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest -q`, `uv run scripts/gen_codex_manifests.py --check`, `bash scripts/verify-marketplace.sh`.

## Review Focus

1. **A user types while `arm` is still reading the transcript.** `cancel` has run, so the late `arm` must not arm. This is `cancelled-at` versus the hook's start time. Test: Task 1, `race_cancel_during_transcript_wait`.
2. **Laptop sleep past the deadline.** The sleeper must use wall-clock time and fire on its first slice after waking. Test: Task 1, `wallclock_jump` (fake the clock with a deadline already in the past).
3. **Transcript lines that are huge or not JSON, or a missing transcript.** No crash, no arm. Test: Task 1, `transcript_garbage`.
4. **Two sleepers alive at once** (verified: the harness does not stop the older one). Only the newest may fire. Test: Task 1, `supersede`.
5. **The state dir is deleted mid-sleep** (by `end`, or by the user). The sleeper exits 0 without firing. Test: Task 1, `end_mid_sleep`.

---

### Task 1: Core script `idle-handoff.sh` with self-test

**Files:**
- Create: `session/scripts/idle-handoff.sh` (mode 755)
- Modify: `tests/test_session_scripts.py`. Add the script to `SCRIPTS`. Add a `TestIdleHandoff` class.

**Interfaces:**
- Produces: CLI `idle-handoff.sh <arm|cancel|end> --harness <name>`, which reads hook JSON on stdin, and `idle-handoff.sh --self-test`, which prints `ok` and exits 0 on success. Exit codes: 2 only when `arm` fires, 0 otherwise.
- Hook input fields used: `session_id`, `transcript_path` (arm only).

Behavior, from spec "Core", steps 1 to 6:

- **`arm`** runs these checks in order:
  1. The harness guard.
  2. A valid `session_id`.
  3. Exit if `fired` exists.
  4. Prune state dirs whose mtime is older than 7 days.
  5. Record `start=$(date +%s)`.
  6. Read the bucket: walk the transcript JSONL backward to the newest `type=="assistant"` entry whose `message.usage.cache_creation` has a nonzero `ephemeral_1h_input_tokens` (→ 1h) or `ephemeral_5m_input_tokens` (→ 5m). Retry once per second for up to `SESSION_IDLE_TRANSCRIPT_WAIT`.
  7. Exit unless the bucket is 1h.
  8. Exit if `cancelled-at` ≥ `start`.
  9. Atomically write `armed` with a random token and `deadline = start + int(TTL × FACTOR)`.
  10. Loop: sleep `SESSION_IDLE_SLICE`. Exit 0 if the dir is gone or `armed` no longer has this token. When `now ≥ deadline` and the token still matches, write `fired`, remove `armed`, print the wake prompt to stderr and exit 2.
- **`cancel`** uses builtins only, with no python3: `mkdir -p` the dir, write `$(date +%s)` to `cancelled-at`, and remove `armed` and `fired`.
- **`end`**: `rm -rf` the session dir.

- [ ] **Step 1: Write the failing pytest cases** in `TestIdleHandoff` (`tests/test_session_scripts.py`). Each runs the script with `XDG_STATE_HOME` set to a temp dir, and with `SESSION_IDLE_SLICE=1`, `SESSION_IDLE_TTL_1H=3`, `SESSION_IDLE_TRANSCRIPT_WAIT=1`, so the deadline is 2 s. Each passes the guard by spawning `bash <script>` directly from pytest with `CLAUDE_PID=str(os.getpid())` and `CLAUDE_CODE_ENTRYPOINT=cli` in the env, and with every `GROK_*` variable removed. `$PPID` in the script is then the pytest process. Transcript fixtures are written as JSONL in the temp dir. Required cases and assertions:
  - `fires_once_on_1h`: rc == 2; stderr contains `Invoke the session:handoff skill now (Skill tool)` and `about 0 minutes`; `fired` exists; `armed` absent. A second `arm` exits 0 immediately (under 1 s) with empty stderr.
  - `no_arm_on_5m` / `no_arm_unknown_bucket` / `transcript_garbage` (a non-JSON line, a 1 MB line, a missing file): rc == 0, no `armed`, no stderr.
  - `bucket_from_newest_nonzero`: the last assistant entry has all-zero `cache_creation` and an earlier one has 1h tokens; the script fires.
  - `cancel_stops_sleeper`: start `arm`, run `cancel` after 0.5 s; `arm` exits 0, no `fired`, `cancelled-at` exists.
  - `race_cancel_during_transcript_wait`: the transcript appears only after 1.5 s (`SESSION_IDLE_TRANSCRIPT_WAIT=3`), and `cancel` runs at 0.5 s; rc == 0 and `armed` never written.
  - `supersede`: start arm A, then arm B 0.5 s later; A exits 0 without stderr; B exits 2.
  - `end_mid_sleep`: start `arm`, run `end` at 0.5 s; rc == 0, no stderr, dir gone.
  - `wallclock_jump`: set `SESSION_IDLE_TTL_1H=0`, so the deadline is the start; fires on the first slice.
  - `cancel_clears_fired`: after a fire, `cancel`, then `arm` arms and fires again.
  - `guard_rejects`: with `GROK_HOOK_EVENT=stop` set; with `CLAUDE_CODE_ENTRYPOINT=sdk-cli`; with `CLAUDE_PID` not equal to the parent. Each gives rc == 0 in under 1 s, with no state dir created.
  - `rejects_bad_input`: an unsafe `session_id` (`../x`), an integer `session_id`, a JSON array, non-JSON, empty stdin, the unknown subcommand `frob`, and `--harness codex` or no `--harness`. Each gives rc == 0, no stdout, no stderr, nothing outside the temp dir.
  - `cancel_without_python`: `cancel` with `PATH` restricted to bash, mkdir, date, rm and cat symlinks (the pattern in `apply-title.sh` self-test case l) works and writes `cancelled-at`.
  - `prunes_old_state`: a sibling session dir with mtime 8 days old is removed by `arm`; one 1 day old is kept.

- [ ] **Step 2: Run them and confirm they fail.** Run `uv run pytest -q tests/test_session_scripts.py -k IdleHandoff`. Expected: FAIL, because the script does not exist.

- [ ] **Step 3: Implement `session/scripts/idle-handoff.sh`** per the behavior above. Header comment in the style of `apply-title.sh`. Add a `--self-test` that covers at least the fire-once, cancel, supersede, guard and bad-input cases with the same short env values. It must leave its cwd clean and set `XDG_STATE_HOME` to a temp dir that it removes. It prints `ok`. Random token: `$RANDOM$RANDOM$$` plus the epoch, or python3 `secrets`, at the implementer's choice. Keep it bash 3.2 safe: no `mapfile`, no `${var,,}`.

- [ ] **Step 4: Run the tests and confirm they pass.** Run `uv run pytest -q tests/test_session_scripts.py` and `bash session/scripts/idle-handoff.sh --self-test`. Expected: all pass, and the self-test prints `ok`.

- [ ] **Step 5: Run `shellcheck session/scripts/idle-handoff.sh`** (ignore SC1091 if it appears). Expected: no warnings.

- [ ] **Step 6: Commit**: `feat(session): add idle-handoff core script with self-test`.

### Task 2: Wire the hooks, requirements and docs

**Files:**
- Modify: `session/hooks/hooks.json`
- Modify: `tests/test_session_scripts.py`, `test_hooks_json_points_at_existing_script`
- Modify: `session/requirements.json` (python3 `why`)
- Modify: `README.md`, `### session` section

**Interfaces:**
- Consumes: the Task 1 CLI `idle-handoff.sh <arm|cancel|end> --harness claude`.

- [ ] **Step 1: Update the test first.** `test_hooks_json_points_at_existing_script` must now expect:
  - `SessionStart`: unchanged.
  - `UserPromptSubmit`: one entry with two hooks, `scripts/apply-title.sh` and then `scripts/idle-handoff.sh` with `cancel --harness claude`. Each has a timeout of 10 or less.
  - `Stop`: one entry, one hook, running `scripts/idle-handoff.sh arm --harness claude`, with `"asyncRewake": true` and `"timeout": 3300`.
  - `SessionEnd`: one entry, one hook, running `scripts/idle-handoff.sh end --harness claude`, with `"timeout": 5`.

  Generalize the command regex so a command may carry arguments after the script path, for example `bash "${CLAUDE_PLUGIN_ROOT}/scripts/idle-handoff.sh" arm --harness claude`.

- [ ] **Step 2: Run the test and confirm it fails.** Run `uv run pytest -q tests/test_session_scripts.py -k hooks_json`. Expected: FAIL.

- [ ] **Step 3: Edit `session/hooks/hooks.json`.** Commands follow the existing form: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/idle-handoff.sh" <sub> --harness claude`, with `"shell": "bash"`.

- [ ] **Step 4: Update the docs.**
  - In `requirements.json`, extend the python3 `why` with "; the idle-handoff trigger stays silent without it".
  - In `README.md`, change "Two hooks" to describe the four hooks, and add a short paragraph on the idle trigger. It wakes an idle interactive Claude Code session at 80% of a 1h prompt cache and runs an end-of-session handoff, once, until the user types. It does nothing on the 5m cache, in `claude -p`, or under other harnesses (Codex, grok and agy are tracked in #118, #119 and #120). The defaults can be tuned with the `SESSION_IDLE_*` env vars.
  - Also update the `session/.claude-plugin/plugin.json` `description` with one clause about the idle trigger. Do not change the version.
  - Run `uv run scripts/gen_codex_manifests.py` if the check reports drift.

- [ ] **Step 5: Run the full exit criteria** (Global Constraints). Expected: all five pass. Report the counts.

- [ ] **Step 6: Commit**: `feat(session): wire idle-handoff hooks (Stop asyncRewake, UserPromptSubmit, SessionEnd)`.

### Task 3: Live verification (controller, not the implementer)

Done by the main session, using the scratchpad spike harness (`expect` driving interactive `claude --model haiku --plugin-dir <repo>/session --setting-sources project`, in a throwaway git repo). Env: `SESSION_IDLE_TTL_1H=30`, `SESSION_IDLE_SLICE=2`.

- [ ] **Wake check:** about 24 s after the first reply, the session wakes, invokes `session:handoff`, and writes HANDOFF.md in the throwaway repo.
- [ ] **No re-fire:** after the handoff turn, no second wake within 60 s.
- [ ] **Cancel check:** a prompt typed before the deadline cancels the timer, and only the new turn's timer fires.
- [ ] **`-p` check:** `claude -p` with the plugin returns in under 15 s, with no extra turn.
- [ ] **Report** what was verified and what is still assumed.

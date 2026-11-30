# Idle handoff trigger: design

Date: 2026-11-29. Status: approved 2026-11-29; amended during implementation (facts 8-11, cancel, step 6).

## Intent

`/session:handoff` should run without anyone asking for it when a session has sat idle long
enough that its prompt cache is about to expire. The agent has no clock and runs only when
invoked, so a prompt instruction ("hand off when I've been away a while") cannot do this. An
external trigger has to wake the idle session and hand it the instruction.

The trigger is for every harness the marketplace targets: Claude Code now, then Codex, grok,
and eventually agy (Antigravity). It is deterministic where the harness allows it, and it says
plainly where the harness does not.

## Goals, non-goals, anti-goals

- **Goal:** an idle session (no user prompt, no agent turn) runs an end-of-session
  `/session:handoff` at about 80% of its prompt-cache TTL, once, and then stays quiet until
  the user types again.
- **Goal:** one harness-neutral core (timing, state, markers) with a thin delivery adapter per
  harness.
- **Non-goal (user decision):** a "task finished" trigger. The existing CLAUDE.md instruction
  covers the normal case, and the idle trigger is the deterministic backstop for a session
  that finished but did not hand off. No Stop-block hook is added for case 1.
- **Non-goal (user decision):** handing off on a 5-minute cache. On the 5m bucket the trigger
  does nothing; four idle minutes are usually the user reading or thinking.
- **Anti-goal:** a hook that blocks a harness in the foreground for 48 minutes. grok loads
  Claude hooks from `~/.claude/settings.json` and ignores `asyncRewake`, so it would run a
  sleeper in the foreground. Every adapter must refuse to sleep unless it knows its harness
  runs it in the background.
- **Anti-goal:** re-firing. The handoff turn itself ends in a Stop event; without a guard the
  trigger would wake the session every 48 minutes forever, each wake a paid turn.
- **Anti-goal:** typing into a terminal (tmux send-keys) or `--resume -p` against a live
  session. Neither is used.

## Facts this design rests on

Verified on this machine, 2026-11-29 (spike: interactive `claude` 2.1.332 under a pty, Haiku,
hooks from a `--settings` file; scripts and logs in the session scratchpad, not the repo):

1. A `Stop` command hook with `"asyncRewake": true` runs in the background; when it exits 2,
   an idle interactive session wakes at once and the model acts on the hook's stderr text (it
   replied with the requested word 30 s after going idle).
2. `timeout` is enforced on `asyncRewake` hooks: a hook with `timeout: 10` and a 25 s sleep
   got SIGTERM at about 9 s. See item 7 for long timeouts.
3. The wake turn ends in another `Stop` event, with `stop_hook_active: true`.
4. Stop hook input carries `session_id`, `transcript_path`, `cwd`, `stop_hook_active`,
   `last_assistant_message`, `background_tasks`, `session_crons`, `permission_mode`,
   `prompt_id`, `effort`, `scratchpad_dir`, `hook_event_name`.
5. The cache bucket is visible in the transcript: each assistant entry's
   `message.usage.cache_creation` has `ephemeral_1h_input_tokens` and
   `ephemeral_5m_input_tokens`. This machine's main conversations use the 1h bucket;
   Claude Code drops to 5m in usage overage (docs, `prompt-caching` page).
6. `agentbus stop-hook` already runs on Stop and reads `stop_hook_active`, so that field is
   not a reliable signal that *this* trigger caused the continuation.
7. A 660 s sleeper under `timeout: 3000` fired and woke the session, so the timeout holds
   past the 600 s default. A new Stop does not stop an older sleeper: both ran at once. When
   the session exited, every running sleeper got SIGTERM and none was left running.
8. Headless `claude -p` waits for a running `asyncRewake` hook and runs the woken turn
   before exiting (a 20 s sleeper made a `-p` run take 30 s and add a reply). Its hooks see
   `CLAUDE_CODE_ENTRYPOINT=sdk-cli` and `CLAUDE_CODE_SESSION_ATTENDED=0`; an interactive
   session's hooks see `cli` and `1`. In both, the hook's parent PID equals `CLAUDE_PID`.
9. grok 1.0.89 runs a Claude-format Stop hook from `~/.grok/hooks/` with `GROK_HOOK_EVENT`,
   `GROK_SESSION_ID` and `GROK_HOOK_NAME` set, and both camelCase and snake_case input
   fields. A grok started from a Claude Code terminal inherits that terminal's `CLAUDE*`
   variables (including `CLAUDE_CODE_ENTRYPOINT=cli` and a foreign `CLAUDE_PID`), so the
   `CLAUDE*` variables alone do not prove the harness.
10. Subagents end with `SubagentStop`, not `Stop` (docs), so the `Stop` hook sees only the
    main conversation.
11. A wake turn (the `asyncRewake` exit 2, and any other background-task notification)
    fires `UserPromptSubmit` as well, with a `prompt` that starts with `<task-notification>`.
    The live check showed this: a `cancel` on that prompt cleared `fired` and the session
    re-fired every 24 s.

From documentation (not exercised here):

- Codex 0.172: no async hook can start a turn ("finishing a background hook doesn't start a
  new turn"). `codex queue --thread <id> --message <text> [--resume]` queues a message for an
  existing session; the app server's `thread/queue/start` starts it only when the thread is
  loaded and idle. Whether a running TUI picks it up is untested.
- grok 1.0.89: Claude-format hooks (`Stop`, `UserPromptSubmit`, `SessionEnd`, `stopHookActive`),
  reads `~/.claude/settings.json`, ignores `async`/`asyncRewake`. Background shell tasks and
  `/loop` timers wake an idle session, but only when the agent starts them. No documented
  injection into a live TUI.
- agy 1.5.13: hooks `SessionStart`, `PreToolUse`, `PostToolUse`, `PreInvocation`,
  `PostInvocation`, `Stop`; synchronous only; no `UserPromptSubmit`, no `SessionEnd`. Its
  `schedule` tool wakes the agent, but only when the agent creates the schedule. Remote
  control needs a Google sign-in and a browser link.

## Approaches

- **A. Native wake per harness, phased (chosen by the user).** A shared core plus one
  delivery adapter per harness: Claude's `asyncRewake` first, then Codex via `codex queue`
  after a spike, then grok and agy by spike. Harnesses without a working wake are reported as
  unsupported. Most deterministic, uneven coverage.
- **B. Agent-kept timer.** Hook output tells the agent to keep a background idle timer
  running; its exit wakes the agent. Covers Claude, grok and maybe agy, but depends on the
  model obeying, which is the failure being designed away. Codex cannot do it.
- **C. Fold into agentbus.** An idle deadline on `agentbus wait`. Central and
  harness-neutral, but still agent-dependent, couples the session plugin to agentbus, and
  does nothing on Codex.

## Design

### Core: `session/scripts/idle-handoff.sh`

One bash script (python3 for JSON, as its siblings do), with a subcommand per event and an
explicit harness argument: `idle-handoff.sh <arm|cancel|end> --harness <name>`, plus
`--self-test`. An unknown subcommand or harness exits 0 and does nothing (hooks fail open;
the self-test proves the rejection).

State lives in `${XDG_STATE_HOME:-~/.local/state}/session-plugin/idle/<session_id>/`, with
`session_id` restricted to `[A-Za-z0-9_-]+`:

- `armed`: one line, `<token> <deadline-epoch>`. Whoever holds the current token owns the
  timer; any other sleeper exits quietly.
- `fired`: present once the trigger has fired, until the user's next prompt.

**arm** (turn end):

1. Read the hook input. Reject a missing or unsafe `session_id`.
2. If `fired` exists, exit 0. This is the re-fire guard. It deliberately ignores
   `stop_hook_active` (fact 6).
3. Find the cache bucket: walk the transcript backward to the newest assistant entry with
   nonzero `cache_creation`. Retry for up to 10 s, because the transcript is written
   asynchronously. 1h gives a TTL of 3600 s. 5m, or unknown, exits 0 without arming.
4. Unless `cancel` ran after this hook started (it records the time in `canceled-at`), write
   `armed` atomically (temp file plus `mv`). It holds a fresh random token and the deadline
   `hook start + 0.8 × TTL` (2880 s for 1h). Stop fires right after the last model call, so
   the hook's start time is the cache's start.
5. Sleep in short slices (30 s). After each slice, exit 0 if `armed` no longer holds this
   token (superseded or canceled), or if the session's state directory is gone. Compare wall
   clock to the deadline, not slice counts, so laptop sleep cannot stretch the wait. A
   machine that wakes past the deadline fires on its first slice (builder call: the user is
   away, and recording state is still worth one turn even if the cache is already gone).
6. At the deadline, if `armed` still holds this token and the transcript has not been
   modified since `hook start + 10 s`: create `fired`, remove `armed`, and deliver through the
   adapter. A newer transcript means the session is working; that covers a Stop that another
   hook blocked, such as `agentbus stop-hook`, which continues the turn without a prompt. In
   that case the sleeper exits 0, and the turn's own Stop arms a fresh timer. The 10 s slack
   covers the entries Claude Code writes just after Stop.

The 0.8 factor and the slice length are script constants, and the self-test overrides them
through environment variables (for example a 30 s TTL stand-in).

**cancel** (any prompt submitted): remove `armed` and write the current time to `canceled-at`,
so no timer from before this prompt can fire during the turn it starts. This also closes the
race where an `arm` still reading the transcript would arm after the prompt. A prompt whose
text starts with `<task-notification>` is harness-injected, not typed by the user (fact 11),
so it keeps `fired`; any other prompt also removes `fired`. Builtins only, no python3, so it
stays fast on every prompt.

**end** (session end, where the harness has one): remove the session's state directory.
Running sleepers see the directory gone on their next slice and exit.

Pruning: `arm` removes state directories untouched for 7 days.

### Wake prompt

> Idle watchdog (session plugin): this session has been idle about 48 minutes and its prompt
> cache expires in about 12 minutes. The user is away. Invoke the `session:handoff` skill now (Skill
> tool) as an end-of-session handoff, including its go-quiet step. Do not start other work.

The prompt names the Skill tool explicitly: given only "wake P", a woken model did nothing
useful. `session:handoff` has no `disable-model-invocation`, so the model can invoke it.

The idle time and remaining minutes are computed, not fixed text. After the handoff, the
session parks on agentbus (handoff step 6), so only DMs wake it, and `fired` keeps it from
re-arming until the user types.

### Adapter: Claude Code (phase 1)

`session/hooks/hooks.json` gains:

- `Stop`: `bash "${CLAUDE_PLUGIN_ROOT}/scripts/idle-handoff.sh" arm --harness claude`, with
  `"asyncRewake": true` and `"timeout": 3300` (the 2880 s wait plus the transcript retry and
  some margin). Delivery prints the wake prompt to stderr and exits 2.
- `UserPromptSubmit`: `... cancel --harness claude`, synchronous, `timeout: 5`, alongside the
  existing title hook.
- `SessionEnd`: `... end --harness claude`, `timeout: 5`.

Harness guard: `arm --harness claude` arms only when all of these hold, and otherwise exits
0 at once (facts 8 and 9):

- no `GROK_*` variable is set;
- `CLAUDE_CODE_ENTRYPOINT` is exactly `cli` (headless `sdk-cli`, and any entrypoint not yet
  seen, such as the desktop app, are rejected until verified);
- the hook's parent PID equals `CLAUDE_PID`.

So a grok session, or a `-p` run that would otherwise hang for 48 minutes, never arms.

### Adapters: Codex, grok, agy (later phases)

Each phase starts with a spike, against a live interactive session, of the one candidate
delivery path. Then either an adapter (`--harness codex|grok|agy`) or a documented
"unsupported" verdict.

- **Codex (phase 2):** an `async: true` Stop hook runs `arm`, and delivery runs
  `codex queue --thread <session_id> --message <prompt> --resume`. The spike must show that a
  running TUI starts the queued turn while idle, and that nothing is corrupted when it does.
  The hook is installed through the existing `scripts/install.sh` Codex path.
- **grok (phase 3):** with no async hooks, a hook cannot own the timer. The spike tests
  whether a hook can start a detached process that wakes the session through a documented
  channel (`grok agent leader` socket, remote control). Without one, grok is unsupported
  (approach B is out of scope).
- **agy (phase 4):** same question, through the hooks it does have. The expected verdict is
  unsupported, pending the spike.

### Files touched (phase 1)

- `session/scripts/idle-handoff.sh` (new, executable, with `--self-test`)
- `session/hooks/hooks.json`
- `tests/test_session_scripts.py`: add the script to `SCRIPTS`, plus pytest cases that run
  the self-test and the arm/cancel/fire paths with a short TTL stand-in
- `session/requirements.json`: python3's `why` mentions the idle trigger, which stays silent
  without it
- `README.md`, `### session` section: one paragraph on the idle trigger and its limits
- No version bump (project rule). No `docs/ARCHITECTURE.md` change, because no contract
  between plugins changes.

## Second runs, overlap, leftovers

- **Second Stop while a sleeper runs:** the new `arm` writes a new token. The old sleeper sees
  that on its next slice and exits, so only the newest timer can fire.
- **Fired, then woken by an agentbus DM:** that turn's Stop finds `fired` and does not arm.
  The cost is one turn per DM, which already happens today.
- **User returns:** `cancel` clears both files, and the next Stop arms a fresh timer.
- **Crash or kill leftovers:** a stale `armed` with no live sleeper is overwritten by the next
  `arm`. A stale `fired` suppresses arming only until the next user prompt. Directories older
  than 7 days are pruned.
- **Session exits during a sleep:** the harness SIGTERMs the sleeper (fact 7), and `end`
  removes the directory. If a harness ever left one running, it would exit on its next slice
  when it found the directory gone.

## Testing

- Self-test (`--self-test`, which pytest also runs): a smoke set covering fire-once, cancel,
  supersede, the harness guard and bad input, with short env timings. Pytest
  (`TestIdleHandoff` in `tests/test_session_scripts.py`) covers the full matrix: 1h, 5m,
  unknown, garbage and lagging transcripts; every cancel race window; task-notification
  prompts; the activity check; wall-clock jump; `end` mid-sleep; pruning; unsafe session IDs;
  unknown subcommand or harness; and the slice and stdin guards. A TTL stand-in of a few
  seconds keeps it fast.
- Live check, Claude, before real timings: the scratchpad spike harness (interactive
  `claude` under `expect`, `--plugin-dir` pointing at the repo's `session` plugin, a
  throwaway git repo as cwd) runs with a 30 s TTL stand-in. Pass means: a wake after 24 s
  idle; HANDOFF.md written in the throwaway repo; no second wake after the handoff turn; a
  typed prompt before the deadline cancels the timer; and a `claude -p` run returns without
  waiting.
- The exit criteria (five CI checks) pass.

## Left to the builder

The self-test layout (it sets `XDG_STATE_HOME` to a temp dir; there is no other state
location), the exact retry and backoff for the transcript, how the random token is
made, and the README wording.

## Amendment 2026-11-30: hardening (issue #121)

Builder decisions, taken autonomously under the user's instruction to work #121 without
stopping. Items 1, 2, 4, 5 and 8 only narrow when the trigger fires. Item 7 widens it: writes
that no turn follows no longer suppress the wake, which is the fix the review asked for. Items
3, 6, 9 and 10 do not change behavior.

1. **Delivery marker (prefix-independent re-fire guard).** Just before delivering, the
   sleeper writes `delivered` (the epoch second) beside `fired`. `cancel` keeps `fired` when the
   prompt starts with `<task-notification>` *or* a `delivered` marker at most 120 s old exists,
   and always removes `delivered`. So the wake turn keeps `fired` even if the harness changes
   the notification prefix; the cost is that a prompt the user types within 120 s of a wake
   also keeps `fired`, which only skips re-arming until their next prompt.
2. **Harness-injected prompts (fact 12).** `cancel` also keeps `fired` for a prompt that starts
   with `<cross-session-message` (a message from another Claude session). A session cron's
   prompt is indistinguishable from typed text, so it counts as the user's and clears `fired`;
   a session with crons wakes itself on schedule anyway, and its turns end in Stop, which
   re-arms a fresh timer.
3. **Minimum version.** Claude Code 2.1.332, the version verified live. The changelog has no
   entry introducing `asyncRewake` or `CLAUDE_PID`; its earliest mention is a 2.1.287 fix, so
   older versions may work but are unverified. The README states this.
4. **`end` during the transcript wait.** `arm` creates the state directory before the
   transcript wait and never recreates it afterwards: when `end` removes it during the wait,
   `arm` exits without arming.
5. **Cancel between the final token check and the `fired` write.** After writing `fired`,
   the sleeper re-reads `armed`; if it no longer holds its token, it removes `fired` and exits
   0 without delivering. What remains is the gap between that re-read and the exit, a few
   builtin instructions.
6. **Transcript reads.** The probe and the activity check read only the last 4 MiB of the
   transcript (the first, partial line is skipped).
7. **Activity check by entry, not mtime (replaces step 6's mtime test).** At the deadline the
   session counts as working when the transcript holds a `user` or `assistant` entry whose
   `timestamp` is later than `hook start + slack`. Writes no turn follows (`queue-operation`,
   mode toggles, `ai-title`) no longer suppress the wake. The finished turn's own assistant
   entries are timestamped before Stop, so a transcript that only appears on the last retry no
   longer counts as activity. Unparseable timestamps are ignored; if python3 fails at the
   deadline, the check falls back to the mtime test.
8. **Factor clamp.** `SESSION_IDLE_FACTOR` is clamped to at most 0.85 (amended
   2026-11-30, #123; originally 0.9): Claude Code's idle compaction lands at about 3270 s, a
   figure that is unverified, and 0.85 × 3600 = 3060 s stays about 210 s ahead of it.
9. **Docs and tests.** The README lists `SESSION_IDLE_ACTIVITY_SLACK`. Tests poll instead of
   sleeping fixed times, and cover the invalid-`SESSION_IDLE_*` fallbacks and `arm` without
   perl.
10. **Not changed:** `parse_session` still takes the first `"session_id"` match; only
    `[A-Za-z0-9_-]+` ids are acted on, and the hook input is the harness's own JSON, so the
    first match is the top-level field in practice.

Fact 12 (verified 2026-11-30, Claude Code 2.1.332, interactive under `expect`, a
UserPromptSubmit logging hook from `--settings`): a one-shot `CronCreate` prompt fires
UserPromptSubmit with `prompt` equal to the stored text, and its hook input has the same fields
as a typed prompt (`session_id`, `prompt_id`, `permission_mode`, `hook_event_name`, `prompt`).
A message sent from another Claude session fires UserPromptSubmit with a `prompt` that starts
`<cross-session-message from="..." from-name="..." from-mode="...">`.

## Amendment 2026-11-30: spike verdicts (issues #118, #119, #120)

Spikes against live interactive sessions, run in throwaway repos in the session scratchpad.

**Codex (phase 2), codex-cli 0.172.0: the delivery path works; the adapter waits on a user
decision about timing (#118).**
The adapter built from this is specified in `2026-11-30-codex-idle-adapter-design.md`.
- `codex queue --thread <session_id> --message <text>`, without `--resume`, makes a live idle
  TUI run the queued turn in its own process about 1 s later, with one rollout writer.
- An `"async": true` Stop hook (`timeout: 3000`) runs in the background, and a 700 s sleeper in
  it completed and queued the next turn.
- The queued turn fires UserPromptSubmit with `prompt` equal to the queued text, so only the
  `delivered` marker (hardening item 1) keeps `fired` across it.
- When the TUI dies, async hook children keep running and no SessionEnd runs. `codex queue` to
  an exited thread still returns 0 and the message waits for the next resume. An adapter must
  check that the TUI (the hook's parent) is alive before queueing.
- Codex 0.172 parses plugin-shipped hooks (`codex exec` warned about the session plugin's
  `hooks.json`, and the TUI's hook review counted the estack plugins' hooks), so an adapter can
  ship in `session/hooks/hooks.json`. Each hook runs only after the user trusts it in the TUI.
  Whether a trusted plugin hook runs end to end (for example `${CLAUDE_PLUGIN_ROOT}` expansion)
  is unverified and tracked in #122. Codex sets no `CODEX_*` variable for
  hooks; the hook input carries `turn_id`.
- Open: Codex rollouts record cached tokens but no cache TTL, so the idle time cannot come
  from a cache bucket. The options are on #118.

**grok (phase 3), grok 1.0.89: unsupported (#119).** Hooks are synchronous. No documented
channel lets an outside process start a turn in a live TUI; every documented wake (monitor,
background command, `/loop`) is started by the agent itself, which is approach B. A running TUI
had no leader socket and no listening port.

**agy (phase 4), agy 1.5.13: unsupported (#120).** Hooks are synchronous, and there is no
UserPromptSubmit or SessionEnd. A Stop hook's detached child survives, but the hook env holds
only `ANTIGRAVITY_CONVERSATION_ID`. The TUI's local language-server RPC is undocumented and
needs a CSRF token that hooks are not given, so it is not used.

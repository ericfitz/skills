# Codex adapter for the idle-handoff trigger (#118)

Status: approved (human decisions, Eric, 2026-11-30: idle time option A on #118; this short
design approved in session). Extends `2026-11-29-idle-handoff-design.md` (phase 2; see its
2026-11-30 amendment for the spike facts) and relies on `2026-11-30-codex-plugin-hooks-design.md`
(Codex 0.131+ runs plugin hooks once trusted, with `CLAUDE_PLUGIN_ROOT` set).

## Intent

An interactive Codex session that sits idle gets woken once, after 48 idle minutes, to run the
end-of-session `session:handoff`, as Claude Code sessions already are. The user is treated as
away after a long idle; the trigger does not try to track Codex's cache expiry, which Codex does
not expose.

Goals: the same once-per-idle behavior and race handling as the Claude adapter; ship in the
session plugin with no installer step. Non-goals: tracking OpenAI cache retention; `codex exec`
or any non-interactive run; grok and agy (unsupported, #119 and #120). Anti-goals: a wake that
lands in a dead or different process; re-firing every cycle; slowing every prompt.

## Approaches

- **Chosen: a `--harness codex` mode in `session/scripts/idle-handoff.sh`.** Reuses the
  arm/cancel/end state machine (armed token, canceled-at, fired, delivered) that is already
  hardened against races and covered by the self-test.
- Rejected: a separate Codex script (duplicates the state machine and its race fixes).
- Rejected: an installer-managed user-level hook (unnecessary since Codex loads plugin hooks;
  #122 retired that path).

## Design

- **Hook entries.** `session/hooks/hooks.json` gains three Codex entries beside the Claude
  ones: Stop `arm --harness codex` (`"async": true`, `"timeout": 3000`), UserPromptSubmit
  `cancel --harness codex`, SessionEnd `end --harness codex`. Both harnesses load this file, so
  every entry runs under both; each mode's guard must reject the other harness fast, before
  reading stdin. The Claude guard already rejects Codex (`CLAUDE_PID` is not the parent).
- **Codex guard.** The hook's parent process is the interactive Codex TUI: its command is the
  `codex` program and its arguments do not run the `exec` subcommand. Environment variables
  are not used: Codex sets no `CODEX_*` variable for hooks, and a Codex started from a Claude
  terminal inherits `CLAUDE_*`. Applies to arm, cancel and end.
- **Timing.** No cache-bucket probe: arm always uses `SESSION_IDLE_TTL_1H` (3600) ×
  `SESSION_IDLE_FACTOR` (0.8, capped at 0.9; since #123, 0.85) = 48 minutes, with the same env overrides.
- **Activity check.** At the deadline, the session counts as working when the rollout
  (`transcript_path`) was modified later than hook start + slack (the existing mtime test).
  Claude's entry-parsing check does not apply to the rollout format.
- **Delivery.** Arm records the TUI's PID (its parent) at arm time. At the deadline, after
  the existing token, fired and activity checks, it confirms that PID is alive and still a
  `codex` process, writes `delivered`, then runs
  `codex queue --thread <session_id> --message <wake text>` (no `--resume`: an exited thread
  must not be revived). A dead TUI, or a failed `codex queue`, backs out quietly (fired
  removed, nothing printed). The wake text is harness-neutral: it names the `session:handoff`
  skill without the Claude-only "Skill tool" wording.
- **Cancel.** The queued turn's UserPromptSubmit carries the wake text as `prompt`. Codex
  recognizes that turn by the text alone: the prompt must equal the full queued text (the idle
  minutes are the only variable part), and then `fired` is kept so the trigger does not
  re-fire. The `delivered` marker's age plays no part for Codex (it still gates a failed
  `delivered` write before queueing); the Claude adapter keeps the fresh-marker test.
  Human decision (Eric, 2026-12-20, #192): a prompt typed during the up-to-30 s `codex queue`
  call removes the marker, so the marker-based test missed the wake turn and the next idle
  period sent one extra handoff; matching the text closes that race.
- **Docs.** README's idle-trigger paragraph: Codex 0.131+ is supported once the session
  plugin's hooks are trusted in the TUI ("Review hooks"); grok and agy stay unsupported.

## Left to the builder

- How the guard reads the parent's command and arguments (`ps -o comm=,args= -p`), and how the
  self-test fakes a Codex parent and a `codex` binary on PATH (record the queued arguments).
- Self-test coverage: guard accept/reject (Claude parent, `codex exec`, non-codex parent), the
  dead-TUI back-out, delivery arguments, cancel keeping `fired` after delivery, and a second
  arm after fired doing nothing.
- Second run, overlap and leftovers follow the Claude adapter: a newer arm, cancel or end
  silences an older sleeper; state directories older than 7 days are pruned.

## Amendments (2026-11-30, during implementation; ratified by Eric 2026-12-03)

These changed the approved design above after review findings and orchestrator rulings. The
approved text is left as written; where it differs, this section governs.

1. **Denylist.** The Codex guard rejects a `codex` parent whose arguments contain any word equal
   to one of `exec`, `e`, `review`, `app-server`, `exec-server`, `remote-control`, `cloud`,
   `sandbox`, `debug`, `mcp` or `mcp-server` (replaces "do not run the `exec` subcommand"). Known
   false negative: `ps` loses argument boundaries, so a TUI started with a prompt that contains a
   denied word as a separate argument (`codex "review this diff"`) gets no trigger.
2. **2900 s clamp.** Under `--harness codex` the deadline offset is clamped to 2900 s, below the
   3000 s Codex hook timeout. Claude Code is not clamped.
3. **Wrapper shells.** The one-level wrapper the guard steps over is `sh`, `bash`, `zsh`, `dash`,
   `fish`, `ksh`, `tcsh` or `csh` (Codex runs hooks as `$SHELL -lc`). Still one level only.
4. **Claude cancel/end guard.** The Claude guard for `cancel` and `end` requires
   `CLAUDE_PID == PPID`, not only `CLAUDE_CODE_ENTRYPOINT == cli`; this makes "the Claude guard
   already rejects Codex" true for those subcommands. It also amends Decision 4 of
   `2026-11-30-codex-plugin-hooks-design.md`.
5. **Version floor.** The Docs bullet's "Codex 0.131+" is wrong for delivery: plugin hooks need
   0.131 but `codex queue` first shipped in `rust-v0.149.0`, so the trigger needs Codex 0.149+.
   Delivery is verified on 0.172.0. Human decision (Eric, 2026-12-03, option B): 0.149+ is the
   single Codex floor for the whole plugin set, not only the trigger; the README and installer
   comments say 0.149+.
6. **SessionEnd timeout.** The Codex `end` handler (and the Claude one) use `"timeout": 3`:
   Codex caps SessionEnd hook timeouts at 3 s and warns on any higher value.
7. **Delivery race.** If the `delivered` write fails (the state directory was removed by `end`),
   delivery backs out without calling `codex queue`.

## Amendment (2026-12-24, #191): the managed app-server daemon

Human decision (Eric, 2026-12-24): approved as below. It narrows Amendment 1.

Codex now hosts TUI threads in a managed daemon (`codex app-server --listen unix:// ...
--managed-daemon`), and hooks are its children, not the TUI's (confirmed live on 0.180.0). The
denylist rejected `app-server`, so arm, cancel and end did nothing.

1. **Guard.** A `codex` parent whose arguments contain both `app-server` and `--managed-daemon` is
   accepted. The desktop app's own app-server lacks the flag and stays rejected.
2. **Thread check.** The parent no longer proves that the thread is a TUI's, so under the daemon
   `arm` also needs the rollout's first line to give `originator` `codex-tui` and a string
   `source` (a subagent's is an object). Anything else, or an unreadable line, means no wake.
3. **Closed TUI.** No own check: the daemon unloads the thread after the TUI goes, which kills
   the pending async hook and then runs SessionEnd (confirmed live on 0.180.0, as was the wake). The
   deadline's PID check now covers a daemon restart. Known limit: a TUI closed within the unload
   delay (about 60 s) before the deadline leaves the wake queued for its next resume.

Rejected: asking the daemon over its socket (a WebSocket client in a shell hook), and dropping the
parent check to trust the rollout alone. Command hooks have not moved to the exec server as of
0.180.0; that part of #191 stays a watch item.

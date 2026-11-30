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
  `codex` program and no word in its arguments is one of `exec`, `e`, `review`, `app-server`, `exec-server`,
  `remote-control`, `cloud`, `sandbox`, `debug` or `mcp`. Under `--harness codex` the deadline offset
  is clamped to 2900 s, below the 3000 s Codex hook timeout. Environment variables
  are not used: Codex sets no `CODEX_*` variable for hooks, and a Codex started from a Claude
  terminal inherits `CLAUDE_*`. Applies to arm, cancel and end.
- **Timing.** No cache-bucket probe: arm always uses `SESSION_IDLE_TTL_1H` (3600) ×
  `SESSION_IDLE_FACTOR` (0.8, capped at 0.9) = 48 minutes, with the same env overrides.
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
- **Cancel.** Unchanged logic: the queued turn's UserPromptSubmit carries the wake text as
  `prompt`, and the fresh `delivered` marker keeps `fired`, so the trigger does not re-fire.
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

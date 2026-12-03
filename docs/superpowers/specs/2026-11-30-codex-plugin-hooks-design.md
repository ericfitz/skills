# Codex plugin hooks: retire the installer's user-level refresh entry (#122)

Status: approved (human decision, Eric, 2026-11-30, option A). Supersedes the Codex
session-refresh row of `2026-07-31-installer-session-refresh-design.md`.

## Facts

- Codex runs plugin-shipped `hooks/hooks.json` from 0.126.0 on, but the `plugin_hooks` flag gating it was UnderDevelopment and off by default in 0.126-0.130, Stable and on by default in 0.131-0.133, and Removed from 0.134 (the flag is kept only for backward compatibility; plugin hooks always load). So 0.131+ is the supported floor (verified on 0.172.0). Its hook discovery sets
  `PLUGIN_ROOT`, `CLAUDE_PLUGIN_ROOT`, `PLUGIN_DATA` and `CLAUDE_PLUGIN_DATA` in each plugin
  hook's environment (`codex-rs/hooks/src/engine/discovery.rs`, present at `rust-v0.126.0`
  and `rust-v0.172.0`, absent at `rust-v0.125.0`), and runs the command through the shell
  (`command_runner.rs`, `-lc`). So `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/refresh_gh_projects.py"`
  in `issues/hooks/hooks.json` resolves under Codex.
- Codex honors `async` (except on SessionEnd) and the SessionStart matcher values
  `startup|resume|clear|compact`.
- Each plugin hook stays inert until the user trusts it in the Codex TUI ("Review hooks").
- The 2026-07-31 finding (plugin hooks do not fire) was observed on Codex 0.146.0, where the
  `plugin_hooks` flag was already Removed, so the flag was not the cause. The cause was not
  confirmed; untrusted hooks being inert is the likely one. On 0.172.0 the TUI counts the estack
  plugin hooks among hooks needing review.

## Decision

1. Remove the `codex-hook` target and the `--codex-session-hook` flag from
   `scripts/install.sh`. Passing either fails with a message saying it was retired and that
   the issues plugin's own SessionStart hook does the refresh (see #122).
2. A `codex` or `all` install removes the installer's legacy user-level entry from
   `~/.codex/hooks.json`: every SessionStart handler whose command contains both
   `refresh_gh_projects.py` and `/.codex/plugins/cache/estack/` or `/.codex/plugins/cache/efitz-skills/` (every form the installer
   ever wrote, including the pre-rename `cache/estack/github/` path and the `cache/efitz-skills/github/` path written 2026-10-08 to 2026-11-21). A matcher group left with
   no handlers is dropped. Anything else in the file is untouched; any other
   `refresh_gh_projects.py` handler is left in place with a warning. Backup rules are as before
   (`hooks.json.bak` written only when the file is about to change; an existing `.bak` is never
   overwritten). A missing file is a no-op. A malformed file is left untouched with a warning;
   it does not fail the install. A non-object `hooks` or non-array `SessionStart` is treated the same way. A write or backup failure (`OSError`) warns and leaves the file as it was. The backup is created exclusively and the file is replaced through a temp file plus `os.replace`.
3. After a Codex install, print that plugin hooks stay inert until trusted: in an interactive
   Codex session choose "Review hooks" and trust the issues plugin's SessionStart
   `refresh_gh_projects.py` hook. The session plugin's hooks are written for Claude Code and are optional
   under Codex (its handoff hint has no harness check, so it may print there).
4. `session/scripts/idle-handoff.sh`: `cancel` and `end` get the same Claude Code CLI check as
   `arm` (`CLAUDE_CODE_ENTRYPOINT == cli`), so under Codex every subcommand does nothing, as
   README.md already says.

## Second run, overlap, leftovers

The cleanup is idempotent: a second run finds no estack refresh entry and writes nothing.
It writes the file once via temp file and `os.replace`, with an exclusive backup; two overlapping installers can at worst both
remove the same entry. Codex keys hook trust by file and group index (`session_start:1:0`), so
removing a handler or group that is followed by a kept one shifts the later keys
(`source:event:group_index:handler_index`), which can leave those hooks needing review again; the
installer prints a notice only in that case (not when the removed entries are last).

## Amendments (2026-11-30, during the idle-adapter implementation; ratified by Eric 2026-12-03)

- **Decision 3.** The note after a Codex install now also says: to get the idle-handoff trigger
  in Codex, trust the session plugin's three `idle-handoff.sh ... --harness codex` hooks. Its other
  hooks (the handoff hint, the title) remain optional. See `2026-11-30-codex-idle-adapter-design.md`.
- **Decision 4.** `cancel` and `end` require `CLAUDE_PID == PPID` in addition to the CLI
  entrypoint check, so they do nothing under Codex even when Codex inherits `CLAUDE_*` variables.
- **Version floor.** Human decision (Eric, 2026-12-03): the supported Codex floor is 0.149+ for the
  whole plugin set, not 0.131+ as the Facts section says; plugin hooks load from 0.131, but the
  idle trigger needs `codex queue` (0.149), and one floor is simpler to state. The Facts text is
  left as written; this governs.

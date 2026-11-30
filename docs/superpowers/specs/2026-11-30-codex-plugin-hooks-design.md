# Codex plugin hooks: retire the installer's user-level refresh entry (#122)

Status: approved (human decision, Eric, 2026-11-30, option A). Supersedes the Codex
session-refresh row of `2026-07-31-installer-session-refresh-design.md`.

## Facts

- Codex runs plugin-shipped `hooks/hooks.json` from 0.126.0 on. Its hook discovery sets
  `PLUGIN_ROOT`, `CLAUDE_PLUGIN_ROOT`, `PLUGIN_DATA` and `CLAUDE_PLUGIN_DATA` in each plugin
  hook's environment (`codex-rs/hooks/src/engine/discovery.rs`, present at `rust-v0.126.0`
  and `rust-v0.172.0`, absent at `rust-v0.125.0`), and runs the command through the shell
  (`command_runner.rs`, `-lc`). So `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/refresh_gh_projects.py"`
  in `issues/hooks/hooks.json` resolves under Codex.
- Codex honors `async` (except on SessionEnd) and the SessionStart matcher values
  `startup|resume|clear|compact`.
- Each plugin hook stays inert until the user trusts it in the Codex TUI ("Review hooks").
- The 2026-07-31 finding (plugin hooks do not fire) was true on Codex 0.146.0 behind the
  `plugin_hooks` feature; it no longer holds on 0.172.0 (observed: the TUI counts the estack
  plugin hooks among hooks needing review).

## Decision

1. Remove the `codex-hook` target and the `--codex-session-hook` flag from
   `scripts/install.sh`. Passing either fails with a message saying it was retired and that
   the issues plugin's own SessionStart hook does the refresh (see #122).
2. A `codex` or `all` install removes the installer's legacy user-level entry from
   `~/.codex/hooks.json`: every SessionStart handler whose command contains both
   `refresh_gh_projects.py` and `/.codex/plugins/cache/estack/` (every form the installer
   ever wrote, including the pre-rename `cache/estack/github/` path). A matcher group left with
   no handlers is dropped. Anything else in the file is untouched; any other
   `refresh_gh_projects.py` handler is left in place with a warning. Backup rules are as before
   (`hooks.json.bak` written only when the file is about to change; an existing `.bak` is never
   overwritten). A missing file is a no-op. A malformed file is left untouched with a warning;
   it does not fail the install.
3. After a Codex install, print that plugin hooks stay inert until trusted: in an interactive
   Codex session choose "Review hooks" and trust the issues plugin's SessionStart
   `refresh_gh_projects.py` hook. The session plugin's hooks are Claude Code-specific; trusting
   them under Codex is harmless (point 4) but gains nothing.
4. `session/scripts/idle-handoff.sh`: `cancel` and `end` get the same Claude Code CLI check as
   `arm` (`CLAUDE_CODE_ENTRYPOINT == cli`), so under Codex every subcommand does nothing, as
   README.md already says.

## Second run, overlap, leftovers

The cleanup is idempotent: a second run finds no estack refresh entry and writes nothing.
It writes the file once with a single `write_text`; two overlapping installers can at worst both
remove the same entry. Codex keys hook trust by file and group index (`session_start:1:0`), so
dropping a group that is not the last shifts later groups' keys, which can leave those groups
needing review again; the installer prints this when it drops a group that was not the last.

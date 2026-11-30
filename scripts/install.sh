#!/usr/bin/env bash
# One-step installer for the estack marketplace, for Claude Code and/or
# Codex CLI. Idempotent: adds the marketplace only if missing, installs only
# the plugins not already installed.
#
# Usage: install.sh [claude|codex|all|codex-hook] [--codex-session-hook]
#
#   claude|codex|all       Which harness(es) to install into. Default: all
#                           (whichever of the two CLIs are found on PATH).
#   codex-hook             Only merge the Codex SessionStart hook below;
#                           installs no plugins and never runs the codex CLI.
#   --codex-session-hook   Opt-in: merge a SessionStart entry into
#                           ~/.codex/hooks.json that refreshes
#                           .local/gh-projects.json at the start of each
#                           top-level Codex session. Codex before 0.172 does
#                           not execute plugin-shipped hooks (unlike Claude
#                           Code, which runs issues/hooks/hooks.json
#                           natively); 0.172 loads them but needs each one
#                           trusted (see #122). Never applied without this
#                           flag or the codex-hook target.
#
# Never touches .local/ in this repo, and never modifies
# ~/.codex/hooks.json unless --codex-session-hook or codex-hook is passed.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
MARKETPLACE_NAME="estack"
MARKETPLACE_SOURCE="ericfitz/skills"

usage() {
  cat <<EOF
Usage: $(basename "$0") [claude|codex|all|codex-hook] [--codex-session-hook]

Installs the $MARKETPLACE_NAME marketplace and all its plugins into Claude
Code and/or Codex CLI. Default target is "all" (whichever CLIs are on PATH).
The "codex-hook" target only merges the Codex SessionStart hook below, for
when you install Codex plugins selectively; it installs no plugins.

  --codex-session-hook   Also merge a SessionStart entry into
                          ~/.codex/hooks.json that refreshes
                          .local/gh-projects.json at Codex session start.
                          Opt-in; never applied without this flag or the
                          codex-hook target.
EOF
}

TARGET=""
CODEX_SESSION_HOOK=0

for arg in "$@"; do
  case "$arg" in
    claude|codex|all|codex-hook)
      if [ -n "$TARGET" ]; then
        echo "Only one of claude|codex|all|codex-hook may be given (got '$TARGET' and '$arg')" >&2
        exit 1
      fi
      TARGET="$arg"
      ;;
    --codex-session-hook)
      CODEX_SESSION_HOOK=1
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      usage >&2
      exit 1
      ;;
  esac
done

TARGET="${TARGET:-all}"

if [ "$CODEX_SESSION_HOOK" -eq 1 ] && [ "$TARGET" = "claude" ]; then
  echo "Note: --codex-session-hook has no effect when the target is 'claude' (it only applies to codex)."
fi

# Print the plugin names declared in .claude-plugin/marketplace.json, one per line.
plugin_names() {
  python3 -c "
import json
with open('$REPO_ROOT/.claude-plugin/marketplace.json') as f:
    data = json.load(f)
for p in data['plugins']:
    print(p['name'])
"
}

install_claude() {
  if ! command -v claude >/dev/null 2>&1; then
    echo "claude CLI not found on PATH; skipping Claude Code install."
    return 0
  fi

  echo "== Claude Code =="

  if claude plugin marketplace list --json 2>/dev/null | python3 -c "
import json, sys
data = json.load(sys.stdin)
names = [m.get('name') for m in data]
sys.exit(0 if '$MARKETPLACE_NAME' in names else 1)
"; then
    echo "marketplace '$MARKETPLACE_NAME' already configured"
  else
    echo "+ claude plugin marketplace add $MARKETPLACE_SOURCE"
    if ! claude plugin marketplace add "$MARKETPLACE_SOURCE"; then
      echo "FAILED: claude plugin marketplace add $MARKETPLACE_SOURCE" >&2
      exit 1
    fi
  fi

  local installed
  installed="$(claude plugin list --json 2>/dev/null || echo '[]')"

  local names
  if ! names="$(plugin_names)"; then
    echo "FAILED: could not read plugin names from $REPO_ROOT/.claude-plugin/marketplace.json" >&2
    exit 1
  fi

  local name
  while IFS= read -r name; do
    [ -z "$name" ] && continue
    if printf '%s' "$installed" | python3 -c "
import json, sys
data = json.load(sys.stdin)
ids = [p.get('id', '') for p in data]
sys.exit(0 if '$name@$MARKETPLACE_NAME' in ids else 1)
"; then
      echo "plugin '$name' already installed"
    else
      echo "+ claude plugin install $name@$MARKETPLACE_NAME"
      if ! claude plugin install "$name@$MARKETPLACE_NAME"; then
        echo "FAILED: claude plugin install $name@$MARKETPLACE_NAME" >&2
        exit 1
      fi
    fi
  done <<< "$names"
}

# Merge a SessionStart hook into ~/.codex/hooks.json that resolves and runs
# the highest installed issues plugin version's refresh_gh_projects.py at
# run time, so plugin upgrades never leave the hook stale. Merges (never
# clobbers) an existing hooks.json; idempotent (skips, untouched, if an
# entry already runs the current command or names a refresh_gh_projects.py
# path that exists). An entry whose path matches no file -- for example one
# left from before a plugin rename -- is repointed to the current command and
# the change is printed. A backup is written to
# hooks.json.bak only at the moment the file is actually about to be
# modified, and an existing .bak is never overwritten, so it always holds
# the file's original pre-installer content. Malformed JSON, or JSON that
# doesn't parse to an object, is left completely untouched (no backup, no
# write, no invented structure) — that's the user's to fix or discard.
install_codex_session_hook() {
  local codex_dir="$HOME/.codex"
  local hooks_file="$codex_dir/hooks.json"

  mkdir -p "$codex_dir"

  if ! python3 - "$hooks_file" <<'PYEOF'
import glob
import json
import os
import re
import shutil
import sys
from pathlib import Path

hooks_path = Path(sys.argv[1])
backup_path = hooks_path.parent / (hooks_path.name + ".bak")

command = (
    "bash -c 'p=$(ls -d \"$HOME\"/.codex/plugins/cache/estack/issues/*/scripts/refresh_gh_projects.py "
    "2>/dev/null | sort -V | tail -1); [ -n \"$p\" ] && exec python3 \"$p\"; exit 0'"
)


def refuse(reason: str) -> None:
    print(
        f"REFUSING to modify {hooks_path}: {reason}\n"
        f"Fix or remove the file by hand, then re-run with --codex-session-hook or the codex-hook target.",
        file=sys.stderr,
    )
    sys.exit(1)


if hooks_path.exists():
    try:
        data = json.loads(hooks_path.read_text())
    except json.JSONDecodeError as e:
        refuse(f"not valid JSON ({e})")
    except OSError as e:
        refuse(f"could not be read ({e})")
    if not isinstance(data, dict):
        refuse(f"top-level JSON is a {type(data).__name__}, expected an object")
else:
    data = {}

hooks = data.setdefault("hooks", {})
if not isinstance(hooks, dict):
    refuse('the "hooks" key is not an object')

session_start = hooks.setdefault("SessionStart", [])
if not isinstance(session_start, list):
    refuse('"hooks.SessionStart" is not an array')

def script_path_exists(cmd: str):
    """True/False for whether the refresh_gh_projects.py path (a glob) in cmd matches a file; None if it cannot be judged (no such path, a bare name, a relative path, or another variable)."""
    unquoted = re.sub(r"[\\'\"]", "", cmd)
    match = re.search(r"\S*/refresh_gh_projects\.py", unquoted)
    if not match:
        return None
    pattern = match.group(0).replace("${HOME}", "$HOME").replace("$HOME", str(Path.home()))
    pattern = os.path.expanduser(pattern)
    # Another variable, or a path cut short by a space, cannot be judged: say so, never repoint it.
    if "$" in pattern or not os.path.isabs(pattern):
        return None
    return bool(glob.glob(pattern))


existing = [
    h
    for matcher_entry in session_start
    if isinstance(matcher_entry, dict)
    for h in (matcher_entry.get("hooks", []) or [])
    if isinstance(h, dict) and isinstance(h.get("command"), str) and "refresh_gh_projects.py" in h["command"]
]

if existing:
    repointed = False
    has_current = any(h["command"] == command for h in existing)
    for h in existing:
        if h["command"] == command:
            print(f"{hooks_path}: a SessionStart entry already runs the current refresh_gh_projects.py command; leaving as-is")
            continue
        found = script_path_exists(h["command"])
        if found is None:
            print(
                f"warning: {hooks_path}: could not find a refresh_gh_projects.py path it can check in {h['command']!r}; leaving as-is",
                file=sys.stderr,
            )
        elif found:
            print(f"{hooks_path}: a SessionStart entry references an existing refresh_gh_projects.py; leaving as-is")
        elif has_current:
            print(
                f"warning: {hooks_path}: an entry names a refresh_gh_projects.py path that does not exist, "
                f"but another entry already runs the current command; remove the stale one by hand: {h['command']!r}",
                file=sys.stderr,
            )
        else:
            print(f"{hooks_path}: repointing a SessionStart entry whose refresh_gh_projects.py path does not exist")
            print(f"  old: {h['command']}")
            print(f"  new: {command}")
            h["command"] = command
            repointed = True
            has_current = True
    if not repointed:
        sys.exit(0)
else:
    session_start.append({
        "matcher": "startup",
        "hooks": [
            {
                "type": "command",
                "command": command,
                "shell": "bash",
                "async": True,
            }
        ],
    })

if hooks_path.exists():
    if backup_path.exists():
        print(f"note: {backup_path} already exists; leaving it as the original backup")
    else:
        shutil.copy2(hooks_path, backup_path)
        print(f"backed up {hooks_path} to {backup_path}")

hooks_path.write_text(json.dumps(data, indent=2) + "\n")
print(f"wrote SessionStart refresh_gh_projects.py hook to {hooks_path}")
PYEOF
  then
    echo "FAILED: could not merge SessionStart hook into $hooks_file (see message above)" >&2
    exit 1
  fi
}

install_codex() {
  if ! command -v codex >/dev/null 2>&1; then
    echo "codex CLI not found on PATH; skipping Codex install."
    return 0
  fi

  echo "== Codex =="

  if codex plugin marketplace list --json 2>/dev/null | python3 -c "
import json, sys
data = json.load(sys.stdin)
names = [m.get('name') for m in data.get('marketplaces', [])]
sys.exit(0 if '$MARKETPLACE_NAME' in names else 1)
"; then
    echo "marketplace '$MARKETPLACE_NAME' already configured"
  else
    echo "+ codex plugin marketplace add $MARKETPLACE_SOURCE"
    if ! codex plugin marketplace add "$MARKETPLACE_SOURCE"; then
      echo "FAILED: codex plugin marketplace add $MARKETPLACE_SOURCE" >&2
      exit 1
    fi
  fi

  local installed
  installed="$(codex plugin list --json 2>/dev/null || echo '{"installed": []}')"

  local names
  if ! names="$(plugin_names)"; then
    echo "FAILED: could not read plugin names from $REPO_ROOT/.claude-plugin/marketplace.json" >&2
    exit 1
  fi

  local name
  while IFS= read -r name; do
    [ -z "$name" ] && continue
    if printf '%s' "$installed" | python3 -c "
import json, sys
data = json.load(sys.stdin)
ids = [p.get('pluginId', '') for p in data.get('installed', [])]
sys.exit(0 if '$name@$MARKETPLACE_NAME' in ids else 1)
"; then
      echo "plugin '$name' already installed"
    else
      echo "+ codex plugin add $name@$MARKETPLACE_NAME"
      if ! codex plugin add "$name@$MARKETPLACE_NAME"; then
        echo "FAILED: codex plugin add $name@$MARKETPLACE_NAME" >&2
        exit 1
      fi
    fi
  done <<< "$names"

  if [ "$CODEX_SESSION_HOOK" -eq 1 ]; then
    install_codex_session_hook
  else
    echo "Hint: pass --codex-session-hook to enable the .local/gh-projects.json session-start refresh for Codex (Codex before 0.172 does not run plugin-shipped hooks, so a user-level ~/.codex/hooks.json entry is needed; see #122)."
  fi
}

case "$TARGET" in
  claude)
    install_claude
    ;;
  codex)
    install_codex
    ;;
  all)
    install_claude
    install_codex
    ;;
  codex-hook)
    install_codex_session_hook
    ;;
esac

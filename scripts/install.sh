#!/usr/bin/env bash
# One-step installer for the estack marketplace, for Claude Code and/or
# Codex CLI. Idempotent: adds the marketplace only if missing, installs only
# the plugins not already installed.
#
# Usage: install.sh [claude|codex|all]
#
#   claude|codex|all   Which harness(es) to install into. Default: all
#                      (whichever of the two CLIs are found on PATH).
#
# A codex install also removes the user-level SessionStart entry that earlier
# versions of this installer (the codex-hook target and --codex-session-hook
# flag, both retired) wrote into ~/.codex/hooks.json. Codex 0.131+ (verified on
# 0.172.0) runs the issues plugin's own SessionStart hook once you trust it in Codex ("Review
# hooks"); see #122. No other part of ~/.codex/hooks.json is modified.
#
# Never touches .local/ in this repo.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
MARKETPLACE_NAME="estack"
MARKETPLACE_SOURCE="ericfitz/skills"

usage() {
  cat <<EOF
Usage: $(basename "$0") [claude|codex|all]

Installs the $MARKETPLACE_NAME marketplace and all its plugins into Claude
Code and/or Codex CLI. Default target is "all" (whichever CLIs are on PATH).

A codex install also removes the legacy user-level SessionStart entry from
~/.codex/hooks.json written by earlier installer versions. The codex-hook
target and --codex-session-hook flag are retired.
EOF
}

TARGET=""

for arg in "$@"; do
  case "$arg" in
    claude|codex|all)
      if [ -n "$TARGET" ]; then
        echo "Only one of claude|codex|all may be given (got '$TARGET' and '$arg')" >&2
        exit 1
      fi
      TARGET="$arg"
      ;;
    codex-hook|--codex-session-hook)
      echo "'$arg' is retired; the issues plugin's own SessionStart hook does the refresh once trusted in Codex (Review hooks). The installer now removes the old user-level entry. See #122." >&2
      exit 1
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

# Remove the user-level SessionStart entry earlier installer versions wrote
# into ~/.codex/hooks.json. Codex 0.131+ (verified on 0.172.0) runs the issues
# plugin's own SessionStart hook once trusted (#122), so the entry is redundant. Removes
# every SessionStart handler whose command contains both refresh_gh_projects.py
# and /.codex/plugins/cache/estack/ or /.codex/plugins/cache/efitz-skills/ (every form the installer ever wrote,
# including the pre-rename cache/estack/github/ path); a matcher group left
# with no handlers is dropped. Anything else is untouched; any other
# refresh_gh_projects.py handler stays, with a warning. A backup is written to
# hooks.json.bak only when the file is about to change, and an existing .bak is
# never overwritten. A missing file is a no-op; malformed JSON, or JSON that is
# not an object, is left untouched with a warning and does not fail the install.
# Idempotent: a second run finds nothing and writes nothing.
remove_legacy_codex_session_hook() {
  local hooks_file="$HOME/.codex/hooks.json"

  [ -f "$hooks_file" ] || return 0

  python3 - "$hooks_file" <<'PYEOF'
import json
import os
import shutil
import sys
from pathlib import Path

hooks_path = Path(sys.argv[1])
backup_path = hooks_path.parent / (hooks_path.name + ".bak")


def warn(message: str) -> None:
    print(f"warning: {hooks_path}: {message}", file=sys.stderr)


try:
    data = json.loads(hooks_path.read_text())
except (json.JSONDecodeError, OSError, UnicodeDecodeError) as e:
    warn(f"could not be parsed ({e}); leaving it untouched and not checking for the legacy refresh entry")
    sys.exit(0)
if not isinstance(data, dict):
    warn(f"top-level JSON is a {type(data).__name__}, expected an object; leaving it untouched")
    sys.exit(0)

hooks = data.get("hooks")
if hooks is None:
    sys.exit(0)
if not isinstance(hooks, dict):
    warn('the "hooks" key is not an object; leaving it untouched')
    sys.exit(0)
session_start = hooks.get("SessionStart")
if session_start is None:
    sys.exit(0)
if not isinstance(session_start, list):
    warn('"hooks.SessionStart" is not an array; leaving it untouched')
    sys.exit(0)

LEGACY_DIRS = ("/.codex/plugins/cache/estack/", "/.codex/plugins/cache/efitz-skills/")


def command_of(handler):
    command = handler.get("command") if isinstance(handler, dict) else None
    return command if isinstance(command, str) else ""


def is_legacy(handler) -> bool:
    command = command_of(handler)
    return "refresh_gh_projects.py" in command and any(d in command for d in LEGACY_DIRS)


def is_other_refresh(handler) -> bool:
    return "refresh_gh_projects.py" in command_of(handler) and not is_legacy(handler)


removed = 0
shifted = False  # a kept entry follows a removed one, so Codex trust keys (group/handler index) move
dropped_group = False
kept_groups = []
for group in session_start:
    handlers = group.get("hooks") if isinstance(group, dict) else None
    if not isinstance(handlers, list):
        shifted = shifted or dropped_group
        kept_groups.append(group)
        continue
    if not handlers:
        shifted = shifted or dropped_group
    remaining = []
    removed_here = False
    for handler in handlers:
        if is_legacy(handler):
            removed += 1
            removed_here = True
            continue
        if is_other_refresh(handler):
            warn(f"leaving a non-estack refresh_gh_projects.py handler in place: {command_of(handler)!r}")
        shifted = shifted or removed_here
        remaining.append(handler)
    if remaining or not handlers:
        shifted = shifted or dropped_group
        group["hooks"] = remaining
        kept_groups.append(group)
    else:
        dropped_group = True

if removed == 0:
    sys.exit(0)

hooks["SessionStart"] = kept_groups
target = hooks_path.resolve()  # replace the file a symlink points at, never the link itself
tmp_path = target.parent / (target.name + f".tmp{os.getpid()}")
backup_tmp = backup_path.parent / (backup_path.name + f".tmp{os.getpid()}")


def write_private(path: Path, content: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(content)
    shutil.copymode(target, path)


try:
    try:
        write_private(backup_tmp, target.read_bytes())
        os.link(backup_tmp, backup_path)  # exclusive: fails if a .bak exists, never truncates one
        print(f"backed up {hooks_path} to {backup_path}")
    except FileExistsError:
        print(f"note: {backup_path} already exists; leaving it as the original backup")
    finally:
        try:
            backup_tmp.unlink()
        except OSError:
            pass
    write_private(tmp_path, (json.dumps(data, indent=2) + "\n").encode())
    os.replace(tmp_path, target)
except OSError as e:
    warn(f"could not update ({e}); leaving the legacy refresh entry in place")
    try:
        tmp_path.unlink()
    except OSError:
        pass
    sys.exit(0)
print(
    f"removed {removed} legacy estack refresh_gh_projects.py SessionStart handler(s) from {hooks_path}; "
    "the issues plugin's own hook replaces them"
)
if shifted:
    print(
        "notice: a removed SessionStart handler was followed by others; Codex keys hook trust by "
        "group and handler index, so those later SessionStart hooks may need to be reviewed again in Codex (Review hooks)"
    )
PYEOF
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

  remove_legacy_codex_session_hook

  echo "Note: Codex plugin hooks stay inert until trusted. In an interactive Codex session choose \"Review hooks\" and trust the issues plugin's SessionStart refresh_gh_projects.py hook. To get the idle-handoff trigger in Codex, also trust the session plugin's three idle-handoff.sh ... --harness codex hooks. Its other hooks (the handoff hint, the title) remain optional."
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
esac

#!/bin/bash
# Idle-handoff hook: wake an idle Claude Code or Codex session so it can run the
# session:handoff skill. Usage: idle-handoff.sh <arm|cancel|end> --harness claude|codex,
# hook JSON on stdin. The claude guard needs a real interactive CLI parent (CLAUDE_PID); the
# codex guard needs the Codex TUI, or the managed app-server daemon that hosts TUI threads, as
# parent (codex_tui_pid).
# claude: wakes the session before its 1-hour prompt cache expires (exit 2 with the prompt
# on stderr). codex: no cache probe; it waits SESSION_IDLE_TTL_1H x SESSION_IDLE_FACTOR
# (48 minutes by default), then runs `codex queue --thread <session_id> --message <wake>`
# (never --resume, bounded by SESSION_IDLE_QUEUE_TIMEOUT seconds, default 30; a timeout is a
# failed queue) if the recorded TUI PID is still a codex process with the start time seen at
# arm (a reused PID differs); it never exits 2 and prints nothing. The guard looks the TUI up
# once per hook (main), and do_arm reads that answer. The idle check there is the rollout
# (transcript) mtime only. On Linux, procps derives lstart from the boot time, so a wall-clock
# step during the window reads as a different process and the wake is skipped. Under the daemon
# the recorded PID is the daemon's, and arm wakes only a root thread whose rollout says it came
# from codex-tui (probe). When a TUI closes, the daemon should unload the thread and kill this
# hook (read in the 0.180.0 source).
# shortcut: a TUI closed within the daemon's unload delay (about 60 s) before the deadline still
# gets the wake queued for its next resume; upgrade if that is ever seen in practice.
#   arm     Stop hook (asyncRewake): when the transcript shows the 1h cache bucket, sleep
#           until 0.8 x TTL after the hook started, then print the wake prompt on stderr
#           and exit 2. Any newer arm, cancel or end silences an older sleeper.
#   cancel  UserPromptSubmit hook: remove armed, record the time in canceled-at, and
#           remove fired unless the prompt is harness-injected: it starts
#           <task-notification> or <cross-session-message, or (claude) a delivered marker at
#           most 120 s old exists (the wake turn), or (codex) the prompt is exactly the queued
#           wake text, whatever the marker (a prompt typed during the queue call removes it).
#           Always removes delivered. No python3 or perl
#           (builtins plus date, mkdir and rm), so every prompt stays fast.
#   end     SessionEnd hook: delete the session's state directory.
# State: ${XDG_STATE_HOME:-~/.local/state}/session-plugin/idle/<session_id>/ with files
# armed ("<token> <deadline-epoch>"), fired, delivered (epoch of the last fire), canceled-at.
# A cancel newer than the arm's start (compared by file mtime, sub-second) wins over the arm.
# arm creates the directory before the transcript wait and never recreates it, so an end
# during the wait wins. After writing fired it re-reads armed and backs out if a cancel
# removed it. The transcript probe and activity check read only its last 4 MiB.
# At the deadline arm does not fire when the transcript holds a user or assistant entry
# stamped later than start + slack: the session is working (for example a Stop another hook
# blocked), not idle. If python3 fails there, the transcript mtime is compared instead.
# Env overrides (tests): SESSION_IDLE_ACTIVITY_SLACK, SESSION_IDLE_TTL_1H,
# SESSION_IDLE_FACTOR (clamped to at most 0.85: idle compaction lands near 0.91 x TTL, with margin),
# SESSION_IDLE_SLICE, SESSION_IDLE_TRANSCRIPT_WAIT, SESSION_IDLE_QUEUE_TIMEOUT (codex).
# Fails open: every path exits 0 and prints nothing except a claude fire (exit 2). Run
# with --self-test to check.

# The fixed text codex queues around the idle minutes; the queued turn's prompt equals it
WAKE_START='Idle watchdog (session plugin): this session has been idle about'
WAKE_TAIL='minutes. The user is away. Run the session:handoff skill now as an end-of-session handoff, including its go-quiet step. Do not start other work.'
CODEX_TUI=

# parse_session <json>: set sid from top-level "session_id" using builtins only
parse_session() {
  local re_obj='^[[:space:]]*\{'
  local re_sid='"session_id"[[:space:]]*:[[:space:]]*"([A-Za-z0-9_-]+)"'
  sid=
  [[ $1 =~ $re_obj ]] || return 1
  [[ $1 =~ $re_sid ]] || return 1
  sid=${BASH_REMATCH[1]}
}

# probe <json> <start> <canceled-at path> <harness>: validate the hook input (a JSON object
# with a safe session_id), then print "canceled" when canceled-at was written at or after
# start, else the cache bucket (1h or 5m) of the newest assistant transcript entry with
# nonzero cache_creation tokens, followed by the transcript path on a second line. With
# harness codex there is no cache bucket and the transcript is not opened: it prints 1h (or
# canceled) once session_id and transcript_path are valid. Harness codex-daemon does the same,
# but only when the rollout's first line names originator codex-tui and a source that is a
# string (a subagent's is an object); for any other thread it prints skip. Prints nothing when there is no bucket or on any failure.
probe() {
  python3 -c '
import json, os, re, sys

try:
    d = json.loads(sys.argv[1])
    if not isinstance(d, dict):
        sys.exit(0)
    sid = d.get("session_id")
    if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", sid):
        sys.exit(0)
    tp = d.get("transcript_path")
    if not isinstance(tp, str):
        sys.exit(0)
    codex = sys.argv[4] in ("codex", "codex-daemon")
    if sys.argv[4] == "codex-daemon":
        with open(tp, "rb") as f:
            meta = json.loads(f.readline())["payload"]
        if meta["originator"] != "codex-tui" or not isinstance(meta["source"], str):
            print("skip")
            sys.exit(0)
    lines = []
    if not codex:
        with open(tp, "rb") as f:
            size = f.seek(0, 2)
            off = max(0, size - 4 * 1024 * 1024)
            f.seek(off)
            lines = f.read().split(b"\n")
        if off > 0:
            lines = lines[1:]
    bucket = "1h" if codex else ""
    for raw in reversed(lines):
        try:
            e = json.loads(raw)
            if e.get("type") != "assistant":
                continue
            cc = e["message"]["usage"]["cache_creation"]

            def n(key):
                v = cc.get(key)
                return isinstance(v, int) and not isinstance(v, bool) and v > 0

            if n("ephemeral_1h_input_tokens"):
                bucket = "1h"
                break
            if n("ephemeral_5m_input_tokens"):
                bucket = "5m"
                break
        except Exception:
            continue
    if not bucket:
        sys.exit(0)
    try:
        if os.stat(sys.argv[3]).st_mtime >= float(sys.argv[2]):
            bucket = "canceled"
    except OSError:
        pass
    if "\n" in tp:
        sys.exit(0)
    print(bucket)
    print(tp)
except BaseException:
    pass' "$1" "$2" "$3" "$4" 2>/dev/null
}

# canceled_since <file> <start>: true when the file exists with mtime >= start (perl only)
canceled_since() {
  perl -MTime::HiRes=stat -e '@s = stat($ARGV[0]); exit(@s && $s[9] >= $ARGV[1] ? 0 : 1)' "$1" "$2" 2>/dev/null
}

# arm_guard: a real interactive Claude Code CLI, and we are its direct child
arm_guard() {
  [[ -z $(compgen -v GROK_) ]] || return 1
  [[ ${CLAUDE_CODE_ENTRYPOINT:-} == cli ]] || return 1
  [[ -n ${CLAUDE_PID:-} && $PPID == "$CLAUDE_PID" ]] || return 1
}

# codex_tui_pid: print the PID of the interactive Codex TUI and return 0, else return 1 and
# print nothing. Codex runs hooks through at most one shell, so start at $PPID and step over
# one sh/bash/zsh/dash/fish/ksh/tcsh/csh. Accept a process whose comm basename is exactly codex and whose args
# have no word equal to a non-TUI subcommand (exec, e, review, app-server, exec-server,
# remote-control, cloud, sandbox, debug, mcp, mcp-server). The managed daemon (words app-server
# and --managed-daemon) is also accepted and printed as "<pid> daemon"; the desktop app's own
# app-server lacks that flag.
codex_tui_pid() {
  local p=$PPID c a w ws
  c=$(ps -o comm= -p "$p" 2>/dev/null) || return 1
  case ${c##*/} in
    sh | bash | zsh | dash | fish | ksh | tcsh | csh)
      p=$(ps -o ppid= -p "$p" 2>/dev/null) || return 1
      p=${p//[[:space:]]/}
      [[ $p =~ ^[0-9]+$ ]] || return 1
      c=$(ps -o comm= -p "$p" 2>/dev/null) || return 1
      ;;
  esac
  [[ ${c##*/} == codex ]] || return 1
  a=$(ps -o args= -p "$p" 2>/dev/null) || return 1
  if [[ " $a " == *" app-server "* && " $a " == *" --managed-daemon "* ]]; then
    printf '%s daemon\n' "$p"
    return 0
  fi
  read -ra ws <<<"$a"
  for w in "${ws[@]}"; do
    case $w in
      exec | e | review | app-server | exec-server | remote-control | cloud | sandbox | debug | mcp | mcp-server) return 1 ;;
    esac
  done
  printf '%s\n' "$p"
}

# active_since <transcript> <start> <slack>: true when the transcript's mtime is later than
# start + slack (perl only; a missing file or missing perl counts as no activity)
active_since() {
  perl -MTime::HiRes=stat -e '@s = stat($ARGV[0]); exit(@s && $s[9] > $ARGV[1] + $ARGV[2] ? 0 : 1)' "$1" "$2" "$3" 2>/dev/null
}

# activity_check <transcript> <start> <slack>: exit 0 when the last 4 MiB of the transcript
# hold a user or assistant entry with an ISO-8601 timestamp later than start + slack, 1 when
# not (a missing file counts as no activity), anything else when python3 itself failed
activity_check() {
  python3 -c '
import json, sys
from datetime import datetime, timezone

try:
    path, start, slack = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    limit = start + slack
    try:
        with open(path, "rb") as f:
            size = f.seek(0, 2)
            off = max(0, size - 4 * 1024 * 1024)
            f.seek(off)
            lines = f.read().split(b"\n")
    except FileNotFoundError:
        sys.exit(1)
    if off > 0:
        lines = lines[1:]
    for raw in lines:
        try:
            e = json.loads(raw)
            if e.get("type") not in ("user", "assistant"):
                continue
            ts = e.get("timestamp")
            if not isinstance(ts, str):
                continue
            t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            if t.timestamp() > limit:
                sys.exit(0)
        except Exception:
            continue
    sys.exit(1)
except SystemExit:
    raise
except BaseException:
    sys.exit(3)' "$1" "$2" "$3" 2>/dev/null
}

# transcript_active <transcript> <start> <slack>: activity_check, or the mtime test when
# python3 fails
transcript_active() {
  local rc=0
  activity_check "$1" "$2" "$3" || rc=$?
  ((rc == 0)) && return 0
  ((rc == 1)) && return 1
  active_since "$1" "$2" "$3"
}

do_arm() {
  local sid tui="" tui_start="" tui_now="" kind=$harness
  parse_session "$1" || return 0
  local base=${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/idle
  local dir=$base/$sid
  [[ -e $dir/fired ]] && return 0
  # Prune state of other sessions untouched for 7 days; this session's own directory is
  # never pruned (a resumed session or a crash leftover can be that old). A directory's
  # mtime freezes while files inside it change, so a candidate must also hold no file
  # newer than 7 days.
  local stale
  while IFS= read -r stale; do
    [[ -z $(find "$stale" -type f -mmin -10080 -print -quit 2>/dev/null) ]] && rm -rf "$stale" 2>/dev/null
  done < <(find "$base" -mindepth 1 -maxdepth 1 -type d ! -name "$sid" -mmin +10080 2>/dev/null)
  mkdir -p "$dir" 2>/dev/null || return 0

  # The hook's start time, sub-second when perl is there (whole seconds otherwise: then a
  # cancel in the same second wins, which only ever skips an arm)
  local start
  start=$(perl -MTime::HiRes=time -e 'printf "%.6f", time' 2>/dev/null) || start=
  [[ $start =~ ^[0-9]+\.[0-9]+$ ]] || start=$(date +%s)

  local ttl=${SESSION_IDLE_TTL_1H:-3600} factor=${SESSION_IDLE_FACTOR:-0.8}
  local slice=${SESSION_IDLE_SLICE:-30} wait=${SESSION_IDLE_TRANSCRIPT_WAIT:-10}
  local slack=${SESSION_IDLE_ACTIVITY_SLACK:-10}
  [[ $ttl =~ ^[0-9]+$ ]] || ttl=3600
  [[ $factor =~ ^[0-9]*\.?[0-9]+$ ]] || factor=0.8
  # Idle compaction lands near 0.91 x TTL (unverified): the 0.85 cap wakes 180-210 s ahead
  factor=$(awk -v f="$factor" 'BEGIN { if (f + 0 > 0.85) f = 0.85; print f }' 2>/dev/null) || factor=0.8
  [[ $factor =~ ^[0-9]*\.?[0-9]+$ ]] || factor=0.8
  [[ $slice =~ ^[0-9]+(\.[0-9]+)?$ && ! $slice =~ ^0+(\.0+)?$ ]] || slice=30
  [[ $slack =~ ^[0-9]+(\.[0-9]+)?$ ]] || slack=10
  [[ $wait =~ ^[0-9]+$ ]] || wait=10
  local qt=${SESSION_IDLE_QUEUE_TIMEOUT:-30}
  [[ $qt =~ ^[0-9]+$ && ! $qt =~ ^0+$ ]] || qt=30

  # Codex: the TUI that must still be alive, and still codex, at the deadline
  if [[ $harness == codex ]]; then
    # main's guard already found the TUI: do not look it up a second time
    tui=${CODEX_TUI%% *}
    [[ $CODEX_TUI == *" daemon" ]] && kind=codex-daemon
    [[ -n $tui ]] || return 0
    # The start time tells this process from a later one that reuses the PID
    tui_start=$(ps -o lstart= -p "$tui" 2>/dev/null) || tui_start=
    [[ -n $tui_start ]] || return 0
  fi

  # The transcript is written asynchronously: retry once per second for up to $wait
  local bucket="" tpath="" out i
  for ((i = 0; i <= wait; i++)); do
    out=$(probe "$1" "$start" "$dir/canceled-at" "$kind")
    if [[ -n $out ]]; then
      bucket=${out%%$'\n'*}
      tpath=${out#*$'\n'}
      break
    fi
    ((i < wait)) && sleep 1
  done
  [[ $bucket == 1h ]] || return 0

  local start_s=${start%.*} offset deadline token
  offset=$(awk -v t="$ttl" -v f="$factor" 'BEGIN { printf "%d", t * f }' 2>/dev/null) || return 0
  [[ $offset =~ ^[0-9]+$ ]] || return 0
  # Codex kills its Stop hook at 3000 s: leave room for the transcript wait and one slice
  [[ $harness == codex ]] && ((offset > 2900)) && offset=2900
  deadline=$((start_s + offset))
  token=$$-$RANDOM$RANDOM-$start_s
  # end during the transcript wait removed the directory: do not bring it back
  [[ -d $dir ]] || return 0
  { printf '%s %s\n' "$token" "$deadline" >"$dir/armed.$token" && mv -f "$dir/armed.$token" "$dir/armed"; } 2>/dev/null || {
    rm -f "$dir/armed.$token" 2>/dev/null
    return 0
  }

  local now idle left cur text _
  # A cancel that landed between the probe and the write must still win: re-check by
  # mtime against the hook start (sub-second with perl), then fall back to -nt
  if canceled_since "$dir/canceled-at" "$start" || [[ $dir/canceled-at -nt $dir/armed ]]; then
    read -r cur _ 2>/dev/null <"$dir/armed"
    [[ $cur == "$token" ]] && rm -f "$dir/armed" 2>/dev/null
    return 0
  fi

  while :; do
    sleep "$slice"
    [[ -d $dir ]] || return 0
    cur=
    read -r cur _ 2>/dev/null <"$dir/armed"
    [[ $cur == "$token" ]] || return 0
    now=$(date +%s)
    ((now >= deadline)) || continue
    # The session is working, not idle: its own Stop arms a fresh timer
    if [[ $harness == codex ]]; then
      active_since "$tpath" "$start" "$slack" && return 0
    else
      transcript_active "$tpath" "$start" "$slack" && return 0
    fi
    { : >"$dir/fired"; } 2>/dev/null || return 0
    # A cancel between the token check and the fired write: back out without delivering
    cur=
    read -r cur _ 2>/dev/null <"$dir/armed"
    if [[ $cur != "$token" ]]; then
      rm -f "$dir/fired" 2>/dev/null
      return 0
    fi
    rm -f "$dir/armed" 2>/dev/null
    idle=$(((now - start_s) / 60))
    if [[ $harness == codex ]]; then
      # The wake must reach this very TUI: still alive, still codex and with the start time
      # recorded at arm (a reused PID differs), else back out
      local comm
      comm=$(ps -o comm= -p "$tui" 2>/dev/null) || comm=
      tui_now=$(ps -o lstart= -p "$tui" 2>/dev/null) || tui_now=
      if ! kill -0 "$tui" 2>/dev/null || [[ ${comm##*/} != codex || $tui_now != "$tui_start" ]]; then
        rm -f "$dir/fired" 2>/dev/null
        return 0
      fi
      # A failed write means `end` removed the directory: back out without queueing
      if ! { printf '%s\n' "$now" >"$dir/delivered"; } 2>/dev/null; then
        rm -f "$dir/fired" 2>/dev/null
        return 0
      fi
      printf -v text '%s %s %s' "$WAKE_START" "$idle" "$WAKE_TAIL"
      # A hung codex queue must not hold the hook: perl's alarm survives the exec and kills it
      # (the group's redirect also silences bash's "Alarm clock" job message)
      if ! { perl -e 'alarm shift; exec(@ARGV) or exit 127' "$qt" codex queue --thread "$sid" --message "$text" </dev/null >/dev/null 2>&1; } 2>/dev/null; then
        rm -f "$dir/fired" "$dir/delivered" 2>/dev/null
      fi
      return 0
    fi
    { printf '%s\n' "$now" >"$dir/delivered"; } 2>/dev/null
    left=$(((start_s + ttl - now) / 60))
    ((left >= 0)) || left=0
    printf 'Idle watchdog (session plugin): this session has been idle about %s minutes and its prompt cache expires in about %s minutes. The user is away. Invoke the session:handoff skill now (Skill tool) as an end-of-session handoff, including its go-quiet step. Do not start other work.\n' "$idle" "$left" >&2
    exit 2
  done
}

do_cancel() {
  local sid base dir harness=${2:-}
  parse_session "$1" || return 0
  # Harness-injected prompts (asyncRewake wake turn, background-task notifications) also
  # fire UserPromptSubmit and start work, so they disarm, but they must not clear fired
  local re_notif='"prompt"[[:space:]]*:[[:space:]]*"<(task-notification>|cross-session-message)' keep_fired=0
  [[ $1 =~ $re_notif ]] && keep_fired=1
  base=${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/idle
  dir=$base/$sid
  mkdir -p "$dir" 2>/dev/null || return 0
  # Codex: the wake turn's prompt is exactly the queued text (minutes in the middle), so the
  # text alone identifies it; a prompt typed during the queue call, which removes the
  # delivered marker, cannot hide it. The quoted parts of the pattern match literally.
  if [[ $harness == codex ]]; then
    local re_prompt='"prompt"[[:space:]]*:[[:space:]]*"'
    [[ $1 =~ $re_prompt"$WAKE_START"[[:space:]][0-9]+[[:space:]]"$WAKE_TAIL"\" ]] && keep_fired=1
  elif [[ -f $dir/delivered ]]; then
    # Claude: a fresh delivered marker means this prompt is the wake turn, whatever its prefix
    local dtime="" now
    read -r dtime _ 2>/dev/null <"$dir/delivered"
    now=$(date +%s)
    [[ $dtime =~ ^[0-9]+$ ]] && ((now - 10#$dtime <= 120)) && keep_fired=1
  fi
  rm -f "$dir/delivered" 2>/dev/null
  { printf '%s\n' "$(date +%s)" >"$dir/canceled-at"; } 2>/dev/null
  rm -f "$dir/armed" 2>/dev/null
  ((keep_fired)) || rm -f "$dir/fired" 2>/dev/null
}

do_end() {
  parse_session "$1" || return 0
  rm -rf "${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/idle/$sid" 2>/dev/null
}

# state_scratch NAME: print the path of a new private directory under the plugin's state home
# (never a temp directory) and return 0, or print nothing and return 1. Entries of the parent
# older than a day and a leftover of this name and pid are removed first; the plain mkdir
# makes an existing directory a failure. One call per name per process: a second call
# removes the first call's directory. A relative XDG_STATE_HOME is invalid (XDG) and ignored;
# a symlinked plugin or scratch directory is refused rather than followed.
state_scratch() {
  local home=${XDG_STATE_HOME:-} base dir
  [[ $home == /* ]] || home=$HOME/.local/state
  base=$home/session-plugin/scratch
  [[ -n ${1:-} ]] || return 1
  dir=$base/$1.$$
  [[ -L $home/session-plugin || -L $base ]] && return 1
  (umask 077 && mkdir -p "$base") 2>/dev/null || return 1
  chmod 700 "$base" 2>/dev/null || return 1
  find "$base" -mindepth 1 -maxdepth 1 -mtime +0 -exec rm -rf {} + 2>/dev/null
  rm -rf "$dir" 2>/dev/null
  (umask 077 && mkdir "$dir") 2>/dev/null || return 1
  printf '%s\n' "$dir"
}

selftest() {
  local self tmp fails=0 rc err out
  case "$0" in /*) self=$0 ;; *) self=$PWD/$0 ;; esac
  tmp=$(state_scratch selftest) || exit 1
  trap 'rm -rf "$tmp"' EXIT
  tmp=$(cd "$tmp" && pwd -P) || exit 1
  export GIT_CEILING_DIRECTORIES=$tmp
  # shellcheck disable=SC2046
  unset $(compgen -v GROK_)
  export XDG_STATE_HOME=$tmp/state
  export SESSION_IDLE_SLICE=1 SESSION_IDLE_TTL_1H=3 SESSION_IDLE_TRANSCRIPT_WAIT=1
  export CLAUDE_PID=$$ CLAUDE_CODE_ENTRYPOINT=cli
  local idle=$tmp/state/session-plugin/idle

  fail() { echo "FAIL: $1"; fails=1; }
  # wait_armed <sid>: poll up to 5 s until the sleeper has written armed
  wait_armed() {
    local n
    for ((n = 0; n < 50; n++)); do
      [[ -e $idle/$1/armed ]] && return 0
      sleep 0.1
    done
    return 1
  }
  usage_line() {
    printf '{"type":"assistant","message":{"usage":{"cache_creation":{"ephemeral_1h_input_tokens":%s,"ephemeral_5m_input_tokens":%s}}}}\n' "$1" "$2"
  }
  usage_line 100 0 >"$tmp/tx1h"
  usage_line 0 100 >"$tmp/tx5m"
  # run <sub> <sid> [transcript]: foreground, direct child, so $PPID is this shell
  run() {
    printf '{"session_id":"%s","transcript_path":"%s"}' "$2" "${3:-$tmp/tx1h}" >"$tmp/in.run"
    bash "$self" "$1" --harness claude <"$tmp/in.run" >"$tmp/out.run" 2>"$tmp/err.run"
    rc=$?
  }
  # bg <name> <sub> <sid> [transcript]: background; collect with finish <name>
  bg() {
    printf '{"session_id":"%s","transcript_path":"%s"}' "$3" "${4:-$tmp/tx1h}" >"$tmp/in.$1"
    bash "$self" "$2" --harness claude <"$tmp/in.$1" >"$tmp/out.$1" 2>"$tmp/err.$1" &
    eval "pid_$1=$!"
  }
  finish() {
    local p
    eval "p=\$pid_$1"
    wait "$p"
    rc=$?
  }

  # (a) fires once on the 1h bucket, then the re-fire guard makes the second arm a no-op
  run arm fire-1
  err=$(<"$tmp/err.run")
  [[ $rc == 2 && $err == *"Invoke the session:handoff skill now (Skill tool)"* && $err == *"about 0 minutes"* ]] || fail "(a) fire rc=$rc err=$err"
  [[ -e $idle/fire-1/fired && ! -e $idle/fire-1/armed ]] || fail "(a) state after fire"
  SECONDS=0
  run arm fire-1
  [[ $rc == 0 && ! -s $tmp/err.run && $SECONDS -lt 2 ]] || fail "(a) second arm rc=$rc"

  # (b) cancel clears fired (once the wake turn's delivered marker is stale), then arm
  # fires again
  [[ -s $idle/fire-1/delivered ]] || fail "(b) no delivered marker after fire"
  printf '0\n' >"$idle/fire-1/delivered"
  run cancel fire-1
  [[ $rc == 0 && -e $idle/fire-1/canceled-at && ! -e $idle/fire-1/fired ]] || fail "(b) cancel rc=$rc"
  run arm fire-1
  [[ $rc == 2 ]] || fail "(b) re-arm after cancel rc=$rc"

  # (b3) a fresh delivered marker (the wake turn) keeps fired for an ordinary prompt and is
  # removed; a cross-session message keeps fired too
  [[ -s $idle/fire-1/delivered ]] || fail "(b3) no delivered marker"
  printf '{"session_id":"fire-1","prompt":"anything"}' | bash "$self" cancel --harness claude
  [[ -e $idle/fire-1/fired && ! -e $idle/fire-1/delivered ]] || fail "(b3) fresh delivered marker"
  printf '{"session_id":"fire-1","prompt":"<cross-session-message from=\\"a\\">x"}' |
    bash "$self" cancel --harness claude
  [[ -e $idle/fire-1/fired ]] || fail "(b3) cross-session cleared fired"
  printf '{"session_id":"fire-1","prompt":"typed"}' | bash "$self" cancel --harness claude
  [[ ! -e $idle/fire-1/fired ]] || fail "(b3) typed prompt kept fired"
  run arm fire-1
  [[ $rc == 2 ]] || fail "(b3) re-arm rc=$rc"

  # (b2) a harness-injected task-notification prompt keeps fired
  printf '{"session_id":"fire-1","prompt":"<task-notification>\\nx"}' |
    bash "$self" cancel --harness claude
  [[ -e $idle/fire-1/fired ]] || fail "(b2) notification cleared fired"
  run arm fire-1
  [[ $rc == 0 && ! -s $tmp/err.run ]] || fail "(b2) arm after notification rc=$rc"

  # (c) 5m bucket and a missing transcript do not arm
  run arm five-m "$tmp/tx5m"
  [[ $rc == 0 && ! -s $tmp/err.run && ! -e $idle/five-m/armed ]] || fail "(c) 5m rc=$rc"
  run arm no-tx "$tmp/missing"
  [[ $rc == 0 && ! -s $tmp/err.run && ! -e $idle/no-tx/armed ]] || fail "(c) missing transcript rc=$rc"

  # (d) cancel stops a sleeper
  bg d arm cancel-me
  wait_armed cancel-me || fail "cancel-me sleeper never armed"
  run cancel cancel-me
  finish d
  [[ $rc == 0 && ! -s $tmp/err.d && ! -e $idle/cancel-me/fired && -e $idle/cancel-me/canceled-at ]] || fail "(d) cancel stops sleeper rc=$rc"

  # (e) only the newest sleeper fires
  bg e1 arm super
  wait_armed super || fail "super sleeper never armed"
  bg e2 arm super
  finish e1
  [[ $rc == 0 && ! -s $tmp/err.e1 ]] || fail "(e) older sleeper rc=$rc"
  finish e2
  [[ $rc == 2 ]] || fail "(e) newer sleeper rc=$rc"

  # (f) end mid sleep removes the dir and the sleeper exits quietly
  bg f arm end-me
  wait_armed end-me || fail "end-me sleeper never armed"
  run end end-me
  finish f
  [[ $rc == 0 && ! -s $tmp/err.f && ! -e $idle/end-me ]] || fail "(f) end rc=$rc"

  # (g) the harness guard rejects, with no state dir created
  SECONDS=0
  GROK_HOOK_EVENT=stop run arm g1
  [[ $rc == 0 && ! -e $idle/g1 ]] || fail "(g) GROK env rc=$rc"
  CLAUDE_CODE_ENTRYPOINT=sdk-cli run arm g2
  [[ $rc == 0 && ! -e $idle/g2 ]] || fail "(g) entrypoint rc=$rc"
  CLAUDE_PID=1 run arm g3
  [[ $rc == 0 && ! -e $idle/g3 && $SECONDS -lt 2 ]] || fail "(g) pid rc=$rc"
  # cancel and end are cli-only too: under another entrypoint (or none) an existing
  # state dir must not be removed or modified
  local gcase gsub
  for gcase in sdk-cli unset; do
    for gsub in cancel end; do
      mkdir -p "$idle/g4"
      echo "tok 9999999999" >"$idle/g4/armed"
      if [[ $gcase == unset ]]; then
        (unset CLAUDE_CODE_ENTRYPOINT; run "$gsub" g4; echo "$rc" >"$tmp/rc.g")
        rc=$(<"$tmp/rc.g")
      else
        CLAUDE_CODE_ENTRYPOINT=$gcase run "$gsub" g4
      fi
      [[ $rc == 0 && ! -s $tmp/out.run && ! -s $tmp/err.run ]] || fail "(g) $gsub under $gcase rc=$rc output"
      [[ -e $idle/g4/armed && ! -e $idle/g4/canceled-at ]] || fail "(g) $gsub under $gcase modified state"
      rm -rf "$idle/g4"
    done
  done

  # (g2) the codex guard: a non-codex parent does nothing; a parent whose comm basename is
  # codex (a symlink to bash) is accepted
  local csub
  for csub in arm cancel end; do
    out=$(printf '{"session_id":"g5"}' | bash "$self" "$csub" --harness codex 2>&1)
    rc=$?
    [[ $rc == 0 && -z $out && ! -e $idle/g5 ]] || fail "(g2) codex $csub non-codex parent rc=$rc out=$out"
  done
  mkdir -p "$tmp/fakebin"
  ln -sf /bin/bash "$tmp/fakebin/codex"
  printf '{"session_id":"g6"}' >"$tmp/in.g6"
  "$tmp/fakebin/codex" -c 'bash "$@"; exit $?' x "$self" cancel --harness codex <"$tmp/in.g6" >"$tmp/out.g6" 2>&1
  rc=$?
  [[ $rc == 0 && ! -s $tmp/out.g6 && -e $idle/g6/canceled-at ]] || fail "(g2) codex parent rc=$rc"
  rm -rf "$idle/g6"
  local rw
  for rw in exec app-server mcp-server; do
    rm -rf "$idle/g6"
    "$tmp/fakebin/codex" -c 'bash "$@"; exit $?' "$rw" "$self" cancel --harness codex <"$tmp/in.g6" >"$tmp/out.g6" 2>&1
    rc=$?
    [[ $rc == 0 && ! -s $tmp/out.g6 && ! -e $idle/g6 ]] || fail "(g2) codex $rw accepted or noisy rc=$rc"
  done

  # (g3) codex arm under the fake TUI, with a fake codex on PATH that records its arguments:
  # one delivery, then a dead-TUI back-out
  mkdir -p "$tmp/qbin"
  printf '#!/bin/bash\nprintf "%%s\\n" "$@" >>"%s/queued"\nexit 0\n' "$tmp" >"$tmp/qbin/codex"
  chmod +x "$tmp/qbin/codex"
  printf '{"session_id":"k1","transcript_path":"%s"}' "$tmp/tx1h" >"$tmp/in.k1"
  PATH="$tmp/qbin:$PATH" "$tmp/fakebin/codex" -c 'bash "$@"; exit $?' x "$self" arm --harness codex \
    <"$tmp/in.k1" >"$tmp/out.k1" 2>&1
  rc=$?
  local want="Idle watchdog (session plugin): this session has been idle about 0 minutes. The user is away. Run the session:handoff skill now as an end-of-session handoff, including its go-quiet step. Do not start other work."
  [[ $rc == 0 && ! -s $tmp/out.k1 ]] || fail "(g3) codex arm rc=$rc"
  [[ $(<"$tmp/queued") == "queue
--thread
k1
--message
$want" ]] || fail "(g3) queued args: $(<"$tmp/queued")"
  [[ -e $idle/k1/fired && -e $idle/k1/delivered && ! -e $idle/k1/armed ]] || fail "(g3) state after delivery"
  # (g3b) codex cancel after a delivery: a typed prompt clears fired, the wake text keeps it;
  # a prompt typed during the queue call removed the marker, the wake text must still keep fired
  printf '{"session_id":"k1","prompt":"%s"}' "$want" >"$tmp/in.k1c"
  : >"$idle/k1/fired"
  rm -f "$idle/k1/delivered"
  "$tmp/fakebin/codex" -c 'bash "$@"; exit $?' x "$self" cancel --harness codex <"$tmp/in.k1c" >/dev/null 2>&1
  [[ -e $idle/k1/fired ]] || fail "(g3c) wake text without marker cleared fired"
  printf '{"session_id":"k1","prompt":"%s extra"}' "$want" >"$tmp/in.k1d"
  "$tmp/fakebin/codex" -c 'bash "$@"; exit $?' x "$self" cancel --harness codex <"$tmp/in.k1d" >/dev/null 2>&1
  [[ ! -e $idle/k1/fired ]] || fail "(g3c) wake text plus extra kept fired"
  : >"$idle/k1/fired"
  "$tmp/fakebin/codex" -c 'bash "$@"; exit $?' x "$self" cancel --harness codex <"$tmp/in.k1c" >/dev/null 2>&1
  [[ -e $idle/k1/fired && ! -e $idle/k1/delivered ]] || fail "(g3b) wake text cleared fired"
  printf '%s\n' "$(date +%s)" >"$idle/k1/delivered"
  printf '{"session_id":"k1","prompt":"typed"}' >"$tmp/in.k1c"
  "$tmp/fakebin/codex" -c 'bash "$@"; exit $?' x "$self" cancel --harness codex <"$tmp/in.k1c" >/dev/null 2>&1
  [[ ! -e $idle/k1/fired ]] || fail "(g3b) typed prompt kept fired under codex"
  rm -f "$tmp/queued"
  printf '{"session_id":"k2","transcript_path":"%s"}' "$tmp/tx1h" >"$tmp/in.k2"
  PATH="$tmp/qbin:$PATH" "$tmp/fakebin/codex" -c 'bash "$@"; exit $?' x "$self" arm --harness codex \
    <"$tmp/in.k2" >"$tmp/out.k2" 2>&1 &
  local tpid=$! spid="" n
  wait_armed k2 || fail "k2 sleeper never armed"
  read -r spid _ 2>/dev/null <"$idle/k2/armed"
  spid=${spid%%-*}
  [[ $spid =~ ^[0-9]+$ ]] || fail "(g3) no sleeper pid in armed"
  kill "$tpid" 2>/dev/null
  wait "$tpid" 2>/dev/null
  # the orphaned sleeper backs out at the deadline: wait (up to 13 s) for it to exit
  for ((n = 0; n < 130; n++)); do
    kill -0 "$spid" 2>/dev/null || break
    sleep 0.1
  done
  [[ ! -s $tmp/out.k2 && ! -e $tmp/queued && ! -e $idle/k2/armed && ! -e $idle/k2/fired && ! -e $idle/k2/delivered ]] || fail "(g3) dead TUI back-out"

  # (g4) codex arm under the managed daemon: only a codex-tui root thread is woken
  local dc
  echo '{"type":"session_meta","payload":{"originator":"codex-tui","source":"vscode"}}' >"$tmp/tx-k3"
  echo '{"type":"session_meta","payload":{"originator":"codex_exec","source":"exec"}}' >"$tmp/tx-k4"
  echo '{"type":"session_meta","payload":{"originator":"codex-tui","source":{"subagent":{"other":"x"}}}}' >"$tmp/tx-k5"
  for dc in k3 k4 k5; do
    rm -f "$tmp/queued"
    printf '{"session_id":"%s","transcript_path":"%s"}' "$dc" "$tmp/tx-$dc" >"$tmp/in.$dc"
    PATH="$tmp/qbin:$PATH" SESSION_IDLE_TRANSCRIPT_WAIT=0 "$tmp/fakebin/codex" -c 'shift; bash "$@"; exit $?' \
      app-server --managed-daemon "$self" arm --harness codex <"$tmp/in.$dc" >"$tmp/out.$dc" 2>&1
    rc=$?
    [[ $rc == 0 && ! -s $tmp/out.$dc ]] || fail "(g4) $dc rc=$rc"
    if [[ $dc == k3 ]]; then
      [[ -e $tmp/queued && -e $idle/k3/fired ]] || fail "(g4) daemon TUI thread not woken"
    else
      [[ ! -e $tmp/queued && ! -e $idle/$dc/armed ]] || fail "(g4) $dc woken"
    fi
  done

  # (h) bad input and bad arguments do nothing, quietly
  local in sub
  for in in '{"session_id":"../x"}' '{"session_id":5}' '[]' 'not json' ''; do
    for sub in arm cancel end; do
      out=$(printf '%s' "$in" | bash "$self" "$sub" --harness claude 2>&1)
      rc=$?
      [[ $rc == 0 && -z $out ]] || fail "(h) $sub input '$in' rc=$rc out=$out"
    done
  done
  for sub in "frob --harness claude" "arm" "arm --harness"; do
    # shellcheck disable=SC2086
    out=$(printf '{"session_id":"h-ok","transcript_path":"%s"}' "$tmp/tx1h" | bash "$self" $sub 2>&1)
    rc=$?
    [[ $rc == 0 && -z $out && ! -e $idle/h-ok ]] || fail "(h) args '$sub' rc=$rc out=$out"
  done
  [[ ! -e $tmp/x && ! -e $idle/../x ]] || fail "(h) escaped the state dir"

  ((fails == 0)) && echo ok
  exit $fails
}

main() {
  local sub=${1:-} harness="" input
  shift
  while (($# > 0)); do
    case $1 in
      --harness) harness=${2:-}; shift ;;
    esac
    shift
  done
  # Reject before reading stdin, so a harness that leaves stdin open cannot block us
  case $harness in
    claude)
      case $sub in
        arm) arm_guard || return 0 ;;
        cancel | end)
          [[ ${CLAUDE_CODE_ENTRYPOINT:-} == cli ]] || return 0
          [[ -n ${CLAUDE_PID:-} && $PPID == "$CLAUDE_PID" ]] || return 0
          ;;
        *) return 0 ;;
      esac
      ;;
    codex)
      case $sub in
        arm | cancel | end) CODEX_TUI=$(codex_tui_pid) || return 0 ;;
        *) return 0 ;;
      esac
      ;;
    *) return 0 ;;
  esac
  IFS= read -r -d '' input 2>/dev/null || true
  case $sub in
    arm) do_arm "$input" ;;
    cancel) do_cancel "$input" "$harness" ;;
    end) do_end "$input" ;;
  esac
}

if [[ ${1:-} == --self-test ]]; then
  selftest
fi
main "$@"
exit 0

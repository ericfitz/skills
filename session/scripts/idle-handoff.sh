#!/bin/bash
# Idle-handoff hook: wake an idle Claude Code session so it can run the session:handoff
# skill before its 1-hour prompt cache expires. Usage: idle-handoff.sh <arm|cancel|end>
# --harness claude, hook JSON on stdin.
#   arm     Stop hook (asyncRewake): when the transcript shows the 1h cache bucket, sleep
#           until 0.8 x TTL after the hook started, then print the wake prompt on stderr
#           and exit 2. Any newer arm, cancel or end silences an older sleeper.
#   cancel  UserPromptSubmit hook: remove armed, record the time in canceled-at, and
#           remove fired unless the prompt starts <task-notification> (harness-injected).
#           Builtins only (no python3), so every prompt stays fast.
#   end     SessionEnd hook: delete the session's state directory.
# State: ${XDG_STATE_HOME:-~/.local/state}/session-plugin/idle/<session_id>/ with files
# armed ("<token> <deadline-epoch>"), fired, canceled-at. A cancel newer than the arm's
# start (compared by file mtime, sub-second) wins over the arm.
# At the deadline arm does not fire when the transcript changed after start + slack: the
# session is working (for example a Stop another hook blocked), not idle.
# Env overrides (tests): SESSION_IDLE_ACTIVITY_SLACK, SESSION_IDLE_TTL_1H,
# SESSION_IDLE_FACTOR, SESSION_IDLE_SLICE, SESSION_IDLE_TRANSCRIPT_WAIT.
# Fails open: every path exits 0 and prints nothing except
# a fire (exit 2). Run with --self-test to check.

# parse_session <json>: set sid from top-level "session_id" using builtins only
parse_session() {
  local re_obj='^[[:space:]]*\{'
  local re_sid='"session_id"[[:space:]]*:[[:space:]]*"([A-Za-z0-9_-]+)"'
  sid=
  [[ $1 =~ $re_obj ]] || return 1
  [[ $1 =~ $re_sid ]] || return 1
  sid=${BASH_REMATCH[1]}
}

# probe <json> <start> <canceled-at path>: validate the hook input (a JSON object with a
# safe session_id), then print "canceled" when canceled-at was written at or after start,
# else the cache bucket (1h or 5m) of the newest assistant transcript entry with nonzero
# cache_creation tokens, followed by the transcript path on a second line. Prints nothing
# when there is no bucket or on any failure.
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
    with open(tp, "rb") as f:
        lines = f.read().split(b"\n")
    bucket = ""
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
    pass' "$1" "$2" "$3" 2>/dev/null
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

# active_since <transcript> <start> <slack>: true when the transcript's mtime is later than
# start + slack (perl only; a missing file or missing perl counts as no activity)
active_since() {
  perl -MTime::HiRes=stat -e '@s = stat($ARGV[0]); exit(@s && $s[9] > $ARGV[1] + $ARGV[2] ? 0 : 1)' "$1" "$2" "$3" 2>/dev/null
}

do_arm() {
  local sid
  parse_session "$1" || return 0
  local base=${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/idle
  local dir=$base/$sid
  [[ -e $dir/fired ]] && return 0
  # Prune state of sessions untouched for 7 days
  find "$base" -mindepth 1 -maxdepth 1 -type d -mmin +10080 -exec rm -rf {} + 2>/dev/null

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
  [[ $slice =~ ^[0-9]+(\.[0-9]+)?$ && ! $slice =~ ^0+(\.0+)?$ ]] || slice=30
  [[ $slack =~ ^[0-9]+(\.[0-9]+)?$ ]] || slack=10
  [[ $wait =~ ^[0-9]+$ ]] || wait=10

  # The transcript is written asynchronously: retry once per second for up to $wait
  local bucket="" tpath="" out i
  for ((i = 0; i <= wait; i++)); do
    out=$(probe "$1" "$start" "$dir/canceled-at")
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
  deadline=$((start_s + offset))
  token=$$-$RANDOM$RANDOM-$start_s
  mkdir -p "$dir" 2>/dev/null || return 0
  { printf '%s %s\n' "$token" "$deadline" >"$dir/armed.$token" && mv -f "$dir/armed.$token" "$dir/armed"; } 2>/dev/null || {
    rm -f "$dir/armed.$token" 2>/dev/null
    return 0
  }

  local now idle left cur _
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
    active_since "$tpath" "$start" "$slack" && return 0
    { : >"$dir/fired"; } 2>/dev/null || return 0
    rm -f "$dir/armed" 2>/dev/null
    idle=$(((now - start_s) / 60))
    left=$(((start_s + ttl - now) / 60))
    ((left >= 0)) || left=0
    printf 'Idle watchdog (session plugin): this session has been idle about %s minutes and its prompt cache expires in about %s minutes. The user is away. Invoke the session:handoff skill now (Skill tool) as an end-of-session handoff, including its go-quiet step. Do not start other work.\n' "$idle" "$left" >&2
    exit 2
  done
}

do_cancel() {
  local sid base dir
  parse_session "$1" || return 0
  # Harness-injected prompts (asyncRewake wake turn, background-task notifications) also
  # fire UserPromptSubmit and start work, so they disarm, but they must not clear fired
  local re_notif='"prompt"[[:space:]]*:[[:space:]]*"<task-notification>' keep_fired=0
  [[ $1 =~ $re_notif ]] && keep_fired=1
  base=${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/idle
  dir=$base/$sid
  mkdir -p "$dir" 2>/dev/null || return 0
  { printf '%s\n' "$(date +%s)" >"$dir/canceled-at"; } 2>/dev/null
  rm -f "$dir/armed" 2>/dev/null
  ((keep_fired)) || rm -f "$dir/fired" 2>/dev/null
}

do_end() {
  parse_session "$1" || return 0
  rm -rf "${XDG_STATE_HOME:-$HOME/.local/state}/session-plugin/idle/$sid" 2>/dev/null
}

selftest() {
  local self tmp fails=0 rc err out
  case "$0" in /*) self=$0 ;; *) self=$PWD/$0 ;; esac
  tmp=$(mktemp -d) || exit 1
  trap 'rm -rf "$tmp"' EXIT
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

  # (b) cancel clears fired, then arm fires again
  run cancel fire-1
  [[ $rc == 0 && -e $idle/fire-1/canceled-at && ! -e $idle/fire-1/fired ]] || fail "(b) cancel rc=$rc"
  run arm fire-1
  [[ $rc == 2 ]] || fail "(b) re-arm after cancel rc=$rc"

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
  wait_armed cancel-me
  run cancel cancel-me
  finish d
  [[ $rc == 0 && ! -s $tmp/err.d && ! -e $idle/cancel-me/fired && -e $idle/cancel-me/canceled-at ]] || fail "(d) cancel stops sleeper rc=$rc"

  # (e) only the newest sleeper fires
  bg e1 arm super
  wait_armed super
  bg e2 arm super
  finish e1
  [[ $rc == 0 && ! -s $tmp/err.e1 ]] || fail "(e) older sleeper rc=$rc"
  finish e2
  [[ $rc == 2 ]] || fail "(e) newer sleeper rc=$rc"

  # (f) end mid sleep removes the dir and the sleeper exits quietly
  bg f arm end-me
  wait_armed end-me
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

  # (h) bad input and bad arguments do nothing, quietly
  local in sub
  for in in '{"session_id":"../x"}' '{"session_id":5}' '[]' 'not json' ''; do
    for sub in arm cancel end; do
      out=$(printf '%s' "$in" | bash "$self" "$sub" --harness claude 2>&1)
      rc=$?
      [[ $rc == 0 && -z $out ]] || fail "(h) $sub input '$in' rc=$rc out=$out"
    done
  done
  for sub in "frob --harness claude" "arm --harness codex" "arm" "arm --harness"; do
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
  [[ $harness == claude ]] || return 0
  case $sub in
    arm) arm_guard || return 0 ;;
    cancel | end) ;;
    *) return 0 ;;
  esac
  IFS= read -r -d '' input 2>/dev/null || true
  case $sub in
    arm) do_arm "$input" ;;
    cancel) do_cancel "$input" ;;
    end) do_end "$input" ;;
  esac
}

if [[ ${1:-} == --self-test ]]; then
  selftest
fi
main "$@"
exit 0

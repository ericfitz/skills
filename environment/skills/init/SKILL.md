---
name: init
description: Set up where a repository's issues live (GitHub, agentbus or Jira) by writing .local/issue-tracker.json. Use when asked to set or change a repository's issue tracker, to use agentbus or Jira for issues, or when an issue skill says to run /environment:init. A GitHub repository whose issues are on GitHub needs no setup.
allowed-tools: Bash, Read, Write, Edit
argument-hint: "[github|agentbus|jira] [location]"
---

# init: where this repository's issues live

Writes `<local>/issue-tracker.json`, which `issues:backlog` and `issues:create-issue` read. This skill
is the only writer of that file. The file never holds credentials.

```json
{ "version": 1, "system": "jira", "location": "PROJ" }
```

| `system` | `location` |
|---|---|
| `github` | `owner/repo` |
| `agentbus` | task list, `tasks/<name>` |
| `jira` | Jira project key |

All three keys are required and no others are allowed. Do not write a system or a location form that
is not in the table: ask instead.

## Finding `.local/`

- `.local/` is the directory of that name at the git top level. When a linked worktree has none, it
  is the main checkout's, whole; with neither, the top level's is named. The lookup:

  ```bash
  (
  if [ "$(git rev-parse --is-inside-work-tree 2>/dev/null)" = true ]; then
    top=$(git rev-parse --show-toplevel)
    LOCAL=$top/.local
    if [ ! -d "$LOCAL" ]; then
      gitdir=$(git rev-parse --path-format=absolute --git-dir)
      common=$(git rev-parse --path-format=absolute --git-common-dir)
      main=$(dirname "$common")/.local
      bare=$(git --git-dir="$common" rev-parse --is-bare-repository 2>/dev/null)
      if [ "$gitdir" != "$common" ] && [ -d "$main" ]; then
        if [ "$(basename "$common")" = .git ] || [ "$bare" = true ]; then LOCAL=$main; fi
      fi
    fi
  elif git rev-parse --git-dir >/dev/null 2>&1; then
    echo "no work tree here ($PWD is inside .git/ or a bare repository); run from a checkout" >&2
    exit 1
  else
    LOCAL=$PWD/.local
  fi
  printf '%s\n' "$LOCAL"
  )
  ```

  If the lookup exits non-zero, stop and show its message.

  Run it once, note the absolute path it prints, and use that path literally as `<local>` in every later
  step: never write a bare `$LOCAL` in a later, separate command, because shell variables do not persist
  between commands.

## Process

1. Find `<local>` with the lookup above. Show the current `<local>/issue-tracker.json`, if there is
   one.
2. When there is no setting file, `origin` (`git remote get-url origin`) is on github.com and the
   user named no other system or location, say that no setting is needed and stop. When a setting
   exists and the request names no new one, ask whether to keep it or replace it, and stop on keep; a
   setting that is unreadable or does not match the table can only be replaced. To write one, ask for
   the system and location unless the request named them.
3. For agentbus, warn that a task list is deleted, with all its tasks, after `task_expiry_hours`
   without task activity (14 days by default), and that the user should raise it in the agentbus
   configuration first if the list will hold a backlog.
4. Show the exact file and write it after the user confirms. A request that already named the system
   and location is the confirmation, so an agent can run this without questions. In a linked worktree
   (`git rev-parse --path-format=absolute --git-dir` and `--git-common-dir` differ) whose `<local>` is
   its own (under `git rev-parse --show-toplevel`), first say that only this worktree will see the
   setting, that it is lost with the worktree, and suggest running init in the main checkout. Write to
   a temporary name and move it into place:

   ```bash
   mkdir -p "<local>"
   printf '%s\n' '{ "version": 1, "system": "<system>", "location": "<location>" }' \
     > "<local>/issue-tracker.json.tmp" &&
     mv "<local>/issue-tracker.json.tmp" "<local>/issue-tracker.json"
   ```

5. If git does not already ignore `.local/`, add it to `.gitignore`: when
   `git -C "<local>/.." check-ignore -q .local/issue-tracker.json` exits 1, append the line `.local/`
   to `<local>/../.gitignore`. Any other exit needs no change (0: already ignored; 128: no work tree
   there).
6. Report every file written or changed.

A second run shows the current setting and replaces it only after confirmation. The temporary name
means a failed run leaves the old setting. Of two overlapping runs, the last one wins.

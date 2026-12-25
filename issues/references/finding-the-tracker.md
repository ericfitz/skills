# Finding the tracker

How `backlog` and `create-issue` find where a repository's issues live and reach that system. Run
every command here in the repository whose issues are meant.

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

## Finding the tracker

1. `<local>/issue-tracker.json`, when it exists:

   ```json
   { "version": 1, "system": "jira", "location": "PROJ" }
   ```

   It is valid only with exactly the keys `version`, `system` and `location`, with `version` the
   number 1, `system` one of those below, and `location` a non-empty string of that system's form:

   | `system` | `location` |
   |---|---|
   | `github` | `owner/repo` |
   | `agentbus` | task list, starting with `tasks/` |
   | `jira` | Jira project key |

   If the file is unreadable or not valid, stop, say what is wrong and name `/environment:init`.
   Never fall through to GitHub.
2. No file: first make sure a linked worktree's own `.local/` is not hiding the main checkout's
   setting:

   ```bash
   gitdir=$(git rev-parse --path-format=absolute --git-dir)
   common=$(git rev-parse --path-format=absolute --git-common-dir)
   main=$(dirname "$common")/.local
   if [ "$gitdir" != "$common" ] && [ "$main" != '<local>' ] && [ -e "$main/issue-tracker.json" ]; then
     if [ "$(basename "$common")" = .git ] || [ "$(git --git-dir="$common" rev-parse --is-bare-repository)" = true ]; then
       printf '%s\n' "$main/issue-tracker.json"
     fi
   fi
   ```

   If it prints a path, stop: say that this worktree's own `.local/` hides that setting, and name both
   `<local>` and the printed path. Otherwise, when `origin` (`git remote get-url origin`) is on
   github.com, the system is GitHub and the location is that `owner/repo`.
3. Otherwise stop and name `/environment:init`.

## Reaching the system

- **GitHub:** `gh` (`backlog` runs it through its bundled `gh-issues.py`). Name the repository explicitly in every
  command. If `gh` is not usable, use a GitHub MCP server or skill in the session. If `gh` is not
  authenticated, also point at `/environment:check issues` (or `gh auth login`).
- **agentbus:** follow the installed agentbus skill's task list guidance.
- **Jira:** use the Jira skill or tools in the session.
- **None available:** stop, name what is missing, and never file in a different system.

The issue type, title and body templates, exclusions, ranking, the confirmation before work starts
and closing the issue when done are the same in every system. Map each to what the system offers (an
agentbus task has a subject, description, order and status, but no labels or milestones) and report
what you left out.

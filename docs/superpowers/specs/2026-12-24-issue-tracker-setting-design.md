# Issue tracker setting (#66)

Status: draft, awaiting Eric's approval.

## Intent

The issue skills assume GitHub, and `create-issue` stops until a script that lives only in
`~/Scripts` has been run. After this change a repository says once where its issues live, and
`issues:backlog` and `issues:create-issue` work there, whether that is GitHub, agentbus or Jira.
An ordinary GitHub repository needs no setup.

## Decided by Eric (2026-12-24)

- Systems: GitHub, agentbus and Jira.
- The marketplace builds no Jira access; a Jira skill or plugin is assumed to be installed.
- Skills do not call agentbus APIs directly; they follow the installed agentbus skill.
- GitHub keeps its existing script, and may also be reached through `gh` or a GitHub MCP server.
- Approach A below.

## Use case

Added to `CLAUDE.md`: Eric's own repositories whose issues are tracked in agentbus or Jira
instead of GitHub. Solo and local, as today.

## Approaches

- **A (chosen): a settings file in `.local/`, written by a new `environment:init`.** One more skill
  and one small contract to maintain.
- **B: a line in each project's CLAUDE.md or AGENTS.md.** Least to build, but it is committed, so it
  is visible in public repositories, and scripts cannot read it reliably.
- **C: one backlog and one create-issue skill per system.** Copies the ranking and write-up rules
  three times and builds the Jira access Eric excluded.

## Design

### The setting: `.local/issue-tracker.json`

```json
{ "version": 1, "system": "github", "location": "ericfitz/tmi", "project": "TMI" }
```

| `system` | `location` | `project` |
|---|---|---|
| `github` | `owner/repo` | optional GitHub Project title; `""` means use no project |
| `agentbus` | task list, `tasks/<name>` | not allowed |
| `jira` | Jira project key | not allowed |

- Contract: `environment/references/contracts/issue-tracker.schema.json`, with an example per system
  in `examples/`. No other keys are allowed.
- It is found by the one `.local/` rule. `environment:init` is its only writer.
- It never holds credentials.

### `environment:init` (new skill, instructions only, no script)

1. Find `.local/` by the one rule. Show the current setting, if there is one.
2. Propose a setting. A GitHub `origin` proposes `github` with that `owner/repo` and the linked
   project if there is exactly one. Otherwise ask which system and location.
3. Say whether the session has a skill or tool that reaches that system. A missing one is a
   warning, not a stop: it can be installed later.
4. Show the exact file and write it after the user confirms.
5. If git does not already ignore `.local/`, add it to `.gitignore`.
6. Report every file written or changed.

When the user's request already names the system and location, that is the confirmation, so an
agent can run it without questions. For a GitHub repository with at most one linked project it
says that no setting is needed and writes one only if asked.

A second run shows the current setting and replaces it only after confirmation. The file is
written to a temporary name and moved into place, so a failed run leaves the old setting. Of two
overlapping runs, the last one wins.

### Finding the tracker (both issue skills)

1. The setting file, when it exists. If it is unreadable or does not match the contract, stop and
   name `/environment:init`. Never fall through to GitHub.
2. No file and `origin` is on github.com: GitHub, that `owner/repo`, and the linked project if there
   is exactly one. With several linked projects, use none and suggest `/environment:init`.
3. Otherwise stop and name `/environment:init`.

### Reaching the system

- **GitHub:** the bundled `gh-issues.py` for `backlog` and `gh` for `create-issue`. If `gh` is not
  usable, use a GitHub MCP server or skill in the session.
- **agentbus:** follow the installed agentbus skill's task list guidance.
- **Jira:** use the Jira skill or tools in the session.
- **None available:** stop, name what is missing, and never file in a different system.

What stays the same everywhere: issue type, title and body templates, exclusions, ranking, the
confirmation before work starts, and closing the issue when done. Each skill maps them to what the
system offers (an agentbus task has a subject, description, order and status, but no labels or
milestones) and reports what it left out.

### `create-issue` on GitHub, without the cache

- Labels come from `gh label list`, and milestones from the API, when needed.
- Project: `gh project item-add` by number, then `gh project item-edit` by `--url`, `--field` and
  `--value`. If that fails, report it; the issue still exists.
- `--type` is no longer passed. For `ericfitz/tmi` the API lists three types but `gh` rejects
  `Bug` after creating the issue. Labels carry the type.
- Target: the current repository by default. A named target is a key in `.local/repos.json`; its
  `path` leads to that repository's own setting. If there is no usable path, its
  `github.owner`/`repo` is used.

### Removed

- `issues/scripts/refresh_gh_projects.py`, `issues/hooks/hooks.json`, `tests/test_github_refresh.py`
  and the refresher's cases in `tests/test_local_dir_rule.py` and other tests.
- Every use of `.local/gh-projects.json` and every pointer to `~/Scripts/provision-repo-config.py`.
  The remaining `repos.json` remedies say to add the entry by hand: that file belongs to the user,
  and skills only read it.
- The Codex "trust the issues plugin's hook" note in `scripts/install.sh` and `README.md`. The code
  that removes old refresher hooks from Codex stays.

### Requirements

`gh` becomes optional for `issues`, because an agentbus or Jira repository does not need it.
`.local/issue-tracker.json` is declared as optional configuration with the remedy
`/environment:init`.

## Non-goals

- Any Jira or agentbus client code, or moving issues between systems.
- `dependencies:bump` and `test-ui:vrt`, which read GitHub issues only as background context.
- Deleting existing `gh-projects.json` files or changing `~/Scripts`. Both simply stop being used.

## Limits

- `shortcut:` an agentbus list is deleted after 14 days without task activity by default.
  `environment:init` says so when agentbus is chosen. Upgrade if a backlog is ever lost to it.

## Testing

- The three contract examples validate, and an unknown `system` is rejected.
- Existing structure tests cover the new skill and the `.local/` lookup text.
- Once by hand: `create-issue` and `backlog` in a GitHub repository without a setting file, and in a
  scratch repository set to agentbus. Jira is not tested here: no Jira is available.

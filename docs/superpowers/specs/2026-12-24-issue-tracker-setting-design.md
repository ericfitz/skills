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
{ "version": 1, "system": "jira", "location": "PROJ" }
```

| `system` | `location` |
|---|---|
| `github` | `owner/repo` |
| `agentbus` | task list, `tasks/<name>` |
| `jira` | Jira project key |

- Contract: `environment/references/contracts/issue-tracker.schema.json`, with an example per system
  in `examples/`. All three keys are required and no others are allowed.
- It is found by the one `.local/` rule. `environment:init` is its only writer.
- It never holds credentials.

### `environment:init` (new skill, instructions only, no script)

1. Find `.local/` by the one rule. Show the current setting, if there is one.
2. If `origin` is on github.com and the user named no other system or location, say that no setting
   is needed and stop. Otherwise ask for the system and location, unless the request named them.
3. For agentbus, warn that a task list is deleted, with all its tasks, after `task_expiry_hours`
   without task activity (14 days by default), and that the user should raise it in the agentbus
   configuration first if the list will hold a backlog.
4. Show the exact file and write it after the user confirms. A request that already named the system
   and location is the confirmation, so an agent can run this without questions.
5. If git does not already ignore `.local/`, add it to `.gitignore`.
6. Report every file written or changed.

A second run shows the current setting and replaces it only after confirmation. The file is
written to a temporary name and moved into place, so a failed run leaves the old setting. Of two
overlapping runs, the last one wins.

### Finding the tracker (both issue skills)

1. The setting file, when it exists. If it is unreadable or does not match the contract, stop and
   name `/environment:init`. Never fall through to GitHub.
2. No file and `origin` is on github.com: GitHub, with that `owner/repo`.
3. Otherwise stop and name `/environment:init`.

### Reaching the system

- **GitHub:** the bundled `gh-issues.py` for `backlog` and `gh` for `create-issue`, always with an
  explicit `--repo`. If `gh` is not usable, use a GitHub MCP server or skill in the session.
- **agentbus:** follow the installed agentbus skill's task list guidance.
- **Jira:** use the Jira skill or tools in the session.
- **None available:** stop, name what is missing, and never file in a different system.

What stays the same everywhere: issue type, title and body templates, exclusions, ranking, the
confirmation before work starts, and closing the issue when done. Each skill maps them to what the
system offers (an agentbus task has a subject, description, order and status, but no labels or
milestones) and reports what it left out.

### GitHub Projects

Both skills use the repository's linked project when there is exactly one; otherwise they use none
and say so. `gh-issues.py` changes to match: a lookup of linked projects replaces its scan of every
project the owner has. On 2026-12-24 only `tmi` and `tmi-ux` have issues in a project, and both are
linked to it.

### `create-issue` on GitHub, without the cache

- Labels come from `gh label list`, and milestones from the API, when needed.
- Project: `gh project item-add` by number, then `gh project item-edit` by `--url`, `--field` and
  `--value`. If that fails, report it; the issue still exists.
- `--type` is no longer passed. For `ericfitz/tmi` the API lists three types but `gh` rejects
  `Bug` after creating the issue. Labels carry the type.
- Target: the current repository by default. A named target is a key in `.local/repos.json`; its
  `path` leads to that repository's own setting. With no usable path, stop and say so.

### Removed

- `issues/scripts/refresh_gh_projects.py`, `issues/hooks/hooks.json` and
  `tests/test_github_refresh.py`.
- The refresher in `tests/test_local_dir_rule.py`, `tests/runfiles_structure.py` and
  `tests/fixtures/exposure/gate_skills.json`.
- Every use of `.local/gh-projects.json` and every pointer to `~/Scripts/provision-repo-config.py`,
  including `README.md`, `docs/ARCHITECTURE.md` and the `issues` descriptions in the plugin and
  marketplace manifests. The remaining `repos.json` remedies say to add the entry by hand: that file
  belongs to the user, and skills only read it.
- In `scripts/install.sh`, the messages that say the issues plugin has a refresh hook. The code that
  removes old refresher hooks from Codex stays, and so does the advice to trust the session hooks.

### Requirements

`gh` becomes optional for `issues`, because an agentbus or Jira repository does not need it. Its
minimum version rises from 2.40 to 2.98, which can set a project field by name (2.96 cannot).
`.local/issue-tracker.json` is declared as optional configuration with the remedy
`/environment:init`.

## Non-goals

- Any Jira or agentbus client code, or moving issues between systems.
- `dependencies:bump` and `test-ui:vrt`, which read GitHub issues only as background context.
- Deleting existing `gh-projects.json` files or changing `~/Scripts`. The issue skills stop using both.

## Testing

- The three contract examples validate, and an unknown `system` is rejected.
- `tests/test_local_dir_rule.py` lists `backlog` and `environment:init` as readers of `.local/`.
- `gh-issues.py`: one linked project is used; none or several means no project.
- Once by hand: `create-issue` and `backlog` in a GitHub repository without a setting file, and in a
  scratch repository set to agentbus. Jira is not tested here: no Jira is available.

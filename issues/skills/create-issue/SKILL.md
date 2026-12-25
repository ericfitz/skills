---
name: create-issue
description: Use when filing an issue (bug, feature, task, chore, etc.) in a repository's tracker (GitHub, agentbus or Jira). On GitHub it can also add the issue to the repository's linked Project with a status and set the milestone from the current branch. Infers the issue type from context unless the user specifies one.
allowed-tools: Bash, Read, Grep, Glob
argument-hint: "[target] [issue-type]"
---

# Create Issue

Create a detailed, unambiguous issue where the target repository tracks its issues.

Read `${CLAUDE_PLUGIN_ROOT}/references/finding-the-tracker.md`: it says how to find a repository's
tracker and reach it. Resolve the target (under Inputs) first, then apply the whole reference to the
target repository only, so the current repository needs no tracker to file in a named one.
`${CLAUDE_PLUGIN_ROOT}` is this plugin's install root (if it is not substituted, it is two
directories above this SKILL.md). `<location>` below is the location found for the target.

## Inputs

A single argument that is `bug`, `feature`, `task` or `chore` is the issue type, not a target.

- **target** (optional argument): the repository that receives the issue, the current one by default.
  A named target is a key in the current repository's `<local>/repos.json`
  (`{ "<name>": { "path": "..." } }`, found by the reference's lookup). It is a different repository
  with its own `.local/`: run each of the reference's shell blocks for it in a subshell whose first
  line is `cd "<path>" || exit 1` (the lookup already is one), and get its `origin` with
  `git -C "<path>" remote get-url origin`. With no such key, list the known names and stop; with no
  usable `path`, say so and stop.
- **issue-type** (optional argument): `bug` | `feature` | `task` | `chore` | …. If omitted, infer
  from the conversation and confirm with the user before creating.
- Conversation context: description, evidence, reproduction steps, expected vs. actual behavior,
  acceptance criteria, etc.

## Process

### 1. Determine issue type, labels, and title prefix

- If the user passed or named a type, use it; otherwise infer it from the conversation and **confirm
  with the user** before creating.
- Map type → label(s) + Conventional-Commit prefix:

  | Type | Prefix | Default labels |
  |------|--------|----------------|
  | bug | `fix:` | `bug` (+`api` if an API endpoint is involved) |
  | feature | `feat:` | `enhancement` |
  | task | `chore:` | (none, or `chore` if it exists) |
  | chore | `chore:` | (none, or `chore` if it exists) |

### 2. Build the body (by type)

Use a template matched to the issue type. Omit sections that don't apply.

**Bug:**
```markdown
## Summary
<1-3 sentence description>

## Steps to Reproduce
1. <step>

## Expected Behavior
<what should happen>

## Actual Behavior
<what actually happens>

## Evidence
<logs, payloads, code refs>

## Possible Cause
<root-cause hypotheses with code references>

## Impact
<severity, user-facing impact>

## Environment
<endpoint, client version, content-type, etc.>
```

**Feature / Task:**
```markdown
## Summary
<what to build and why>

## Acceptance Criteria
- [ ] <criterion>

## Notes
<design considerations, references, constraints>
```

### 3. Create the issue

**On another system**, create it through its skill or tools with the same title prefix and body, then
go to step 5.

**On GitHub**, replace each `<...>` below with its literal value, inside the single quotes (write a
`'` inside a value as `'\''`). `<owner>` is the part of `<location>` before the slash.

Read the labels and open milestones:

```bash
gh label list --repo '<location>' --limit 200 --json name --jq '.[].name'
gh api 'repos/<location>/milestones?state=open&per_page=100' --jq '.[].title'
```

- Apply only labels that exist. Omit a missing one and note it. Labels carry the type.
- Use the milestone whose title exactly equals the version in the current branch's name, if there is
  one (`dev/1.4.0` gives `1.4.0`). No fuzzy matching. Read the version in the current checkout, even
  for a named target; no output means no milestone:

  ```bash
  git branch --show-current | grep -Eo '[0-9]+\.[0-9]+(\.[0-9]+)?' | head -n 1
  ```

```bash
gh issue create --repo '<location>' \
  --title '<prefix> <concise description>' \
  --label '<label>' \
  --milestone '<milestone>' \
  --body "$(cat <<'EOF'
<body content>
EOF
)"
```

Repeat `--label` for each label, and drop `--label` or `--milestone` when there is none. Capture the
issue URL.

### 4. Add to the project and set status (GitHub only)

Use the repository's linked project when there is exactly one open one; otherwise use none and say so.

```bash
gh repo view '<location>' --json projectsV2 --jq '[.projectsV2.Nodes[] | select(.closed | not)]'
```

With one project, `<number>` is its `number`:

```bash
gh project item-add '<number>' --owner '<owner>' --url '<issue-url>'
gh project field-list '<number>' --owner '<owner>' --format json --jq '.fields[] | select(.name == "Status") | .options[].name'
```

**Default status:** the option named like "This milestone" if present; otherwise the first option.
The caller may override by naming a status; match it case-insensitively against the option names. If
there is no matching option, leave the status unset and note it. Otherwise set it:

```bash
gh project item-edit '<number>' --owner '<owner>' --url '<issue-url>' --field Status --value '<status>'
```

If any of these commands fails, report it and do not retry in a loop; the issue still exists.

### 5. Report

```
Created: <issue URL or id>
  Tracker:   <system> <location>
  Type:      <type> (<prefix>)
  Labels:    <labels or "none">
  Milestone: <milestone or "none">
  Project:   <title or "none"> (<status or "n/a">)
  Left out:  <what the system or repository did not offer, or "nothing">
```

## Evidence

For bugs, include actual payloads and field values.

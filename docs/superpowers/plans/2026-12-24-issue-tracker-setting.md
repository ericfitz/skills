# Issue Tracker Setting Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `issues:backlog` and `issues:create-issue` work wherever a repository tracks its issues (GitHub, agentbus or Jira), with no setup for a GitHub repository.

**Architecture:** `environment:init` writes `.local/issue-tracker.json`. One shared reference in the issues plugin tells both issue skills how to find the tracker and reach it through whatever is installed. The GitHub metadata cache and its SessionStart hook are deleted.

**Tech Stack:** Markdown skills, Python 3 standard library, `gh`, pytest through `uv run`.

**Spec:** `docs/superpowers/specs/2026-12-24-issue-tracker-setting-design.md`

## Global Constraints

- Setting: `{"version": 1, "system": "github"|"agentbus"|"jira", "location": "<string>"}`; all three keys required, no others allowed.
- An unreadable or invalid setting stops the skill and names `/environment:init`. It never falls through to GitHub.
- `environment:init` is the only writer of the setting. No skill writes `.local/repos.json`.
- No Jira or agentbus client code; no direct agentbus API calls in any skill text.
- `gh` is optional for `issues`, `min_version` `2.98`.
- Do not change any plugin version. Do not touch `~/Scripts` or delete any `gh-projects.json`.
- American English. Never edit generated Codex files by hand: run `uv run scripts/gen_codex_manifests.py`.
- `uv run` everything. Before each commit run all five checks in `CLAUDE.md` "Exit criteria".

## Review Focus

- A setting with an unknown `system` or an extra key: rejected (Task 1 test).
- No linked project, several, or only a closed one: no project is used (Task 2 test).
- A project the owner has but the repository is not linked to: not used (Task 2 test).
- A linked worktree without its own `.local/`: the main checkout's setting is found (Task 2, snippet test).
- A repository whose `origin` is not GitHub and has no setting: the skill stops (Task 2, reference text).

---

### Task 1: The contract and `environment:init`

**Files:**
- Create: `environment/references/contracts/issue-tracker.schema.json`
- Create: `environment/references/contracts/examples/issue-tracker.{github,agentbus,jira}.example.json`
- Create: `environment/skills/init/SKILL.md`
- Create: `tests/test_issue_tracker_contract.py`
- Modify: `tests/test_local_dir_rule.py`, `scripts/verify-marketplace.sh` (`environment:development:check,init`), `README.md` (`### environment`), `docs/ARCHITECTURE.md` (skill catalog row; graph node `envinit` with an edge to both issue skills labeled `issue-tracker.json`), `CLAUDE.md` (use case), `environment/.claude-plugin/plugin.json` and the `environment` entry in `.claude-plugin/marketplace.json` (descriptions mention `init`), generated Codex files

**Interfaces:**
- Produces: `.local/issue-tracker.json` as in Global Constraints; the skill name `environment:init`.

- [ ] **Step 1: Write the failing tests** in `tests/test_issue_tracker_contract.py`

```python
def test_each_example_validates(system):  # parametrized: github, agentbus, jira
    assert validate(example(system), SCHEMA) == []


def test_an_unknown_system_or_extra_key_is_rejected():
    assert validate({"version": 1, "system": "linear", "location": "X"}, SCHEMA)
    assert validate({"version": 1, "system": "jira", "location": "X", "project": "Y"}, SCHEMA)
```

Import `validate` from `schema_check`, and follow its return convention as other contract tests do.

- [ ] **Step 2: Run** `uv run pytest -q tests/test_issue_tracker_contract.py`. Expected: FAIL, schema file missing.
- [ ] **Step 3: Write the schema and examples.** `version` is an integer with `enum: [1]`, `system` an `enum`, `location` a string, `additionalProperties: false`. Example locations: `ericfitz/skills`, `tasks/example-backlog`, `PROJ`. The `location` description states the form per system.
- [ ] **Step 4: Write `environment/skills/init/SKILL.md`.** Description triggers on setting up where a repository's issues live. The body is the spec's six `environment:init` steps in order, then the second-run paragraph. It carries the lookup block exactly as `issues/skills/create-issue/SKILL.md` has it today, including the subshell and the paragraphs before and after it. It writes to a temporary name in `.local/` and renames it.
- [ ] **Step 5: Update the listed derived files.** In `tests/test_local_dir_rule.py`, add the skill to `SNIPPET_FILES` and `READERS_BY_FILE` ("prose reader and writer, carries the snippet"), and the schema to `NOT_READERS` if it names `.local/`. The `CLAUDE.md` use cases line gains: `his own repos whose issues are tracked in agentbus or Jira`. Add `environment:init` to the snippet carriers in the "`.local/` lookup" paragraph of `docs/ARCHITECTURE.md`. Re-render the Mermaid graph with the command in `CLAUDE.md`.
- [ ] **Step 6: `git add` the new files, then run the five checks** (a test reads `git ls-files`). Expected: all pass.
- [ ] **Step 7: Commit** `feat(environment): add init, which records where a repo's issues live (#66)`

### Task 2: Both issue skills use the setting

**Files:**
- Create: `issues/references/finding-the-tracker.md`
- Create: `tests/test_gh_issues.py`
- Modify: `issues/scripts/gh-issues.py` (`find_project`), `issues/skills/backlog/SKILL.md`, `issues/skills/create-issue/SKILL.md`, `issues/requirements.json`, `test-ui/requirements.json` (remedy), `tests/test_local_dir_rule.py`, `tests/test_plugin_structure.py` if its reference counts change, `tests/fixtures/exposure/gate_skills.json` (the pinned line of `def main` in `gh-issues.py`), `docs/ARCHITECTURE.md` (in the "`.local/` lookup" paragraph the carrier is now `issues/references/finding-the-tracker.md`, not `create-issue`)

**Interfaces:**
- Consumes: the setting and skill name from Task 1.
- Produces: `find_project(owner: str, repo: str, project_arg: str | None) -> int | None`, signature unchanged.

- [ ] **Step 1: Write the failing test** in `tests/test_gh_issues.py`. Load the script by path and replace `run_gh` with a fake that answers only `gh repo view <repo> --json projectsV2` and fails on any other call, so the old scan cannot pass.

```python
@pytest.mark.parametrize(
    ("nodes", "want"),
    [
        ([{"number": 2, "closed": False}], 2),
        ([{"number": 2, "closed": False}, {"number": 3, "closed": True}], 2),
        ([], None),
        ([{"number": 3, "closed": True}], None),
        ([{"number": 2, "closed": False}, {"number": 4, "closed": False}], None),
    ],
)
def test_only_a_sole_open_linked_project_is_used(nodes, want): ...
```

  `gh` prints `{"projectsV2": {"Nodes": [...]}}`, with a capital `N` (checked on 2.108.0).

- [ ] **Step 2: Run** `uv run pytest -q tests/test_gh_issues.py`. Expected: FAIL.
- [ ] **Step 3: Replace the auto-detect half of `find_project`** with that lookup. Keep the `--project` half. The existing warning in `main` becomes `Warning: no single linked GitHub Project for this repo. Status and priority will be null.`
- [ ] **Step 4: Write `issues/references/finding-the-tracker.md`**, the one copy of these rules:
  1. The lookup block and its paragraphs, moved from `create-issue`.
  2. "Finding the tracker" from the spec. Validity is spelled out: exactly the three keys, `version` 1, a known `system`, and a `location` of the right form (`owner/repo`; starts with `tasks/`; a Jira project key).
  3. "Reaching the system" from the spec, including the stop when nothing is available, and the sentence on mapping fields and reporting what was left out.
- [ ] **Step 5: Edit `backlog`.** A new first step follows the reference (`${CLAUDE_PLUGIN_ROOT}/references/finding-the-tracker.md`). On GitHub, run `gh-issues.py --repo <location>`; the `--status "Backlog"` fetch, `gh issue comment` and `gh issue close` get `--repo <location>` too. On another system, get the open issues through its skill and continue with the same exclusions, ranking and confirmation. Step 6 closes the issue in the tracker it came from; on GitHub, rely on a `Closes` trailer only when the commit lands on `main` and `<location>` is the `origin` repository; otherwise close it explicitly. Description: "issue", not "GitHub issue".
- [ ] **Step 6: Edit `create-issue`.** Follow the reference first. Then apply the spec's "GitHub Projects" and "`create-issue` on GitHub, without the cache" sections. Commands:

```bash
gh label list --repo "$REPO" --limit 200 --json name --jq '.[].name'
gh api "repos/$REPO/milestones?state=open&per_page=100" --jq '.[].title'
gh repo view "$REPO" --json projectsV2 --jq '[.projectsV2.Nodes[] | select(.closed | not)]'
gh project item-add "$NUMBER" --owner "$OWNER" --url "$ISSUE_URL"
gh project field-list "$NUMBER" --owner "$OWNER" --format json --jq '.fields[] | select(.name == "Status") | .options[].name'
gh project item-edit "$NUMBER" --owner "$OWNER" --url "$ISSUE_URL" --field Status --value "$STATUS"
```

  Keep the default status rule, body templates, prefixes and report. Remove `--type`, the cache, every provisioning pointer, and error rows and notes that no longer apply.
- [ ] **Step 7: Update requirements.** `issues`: `gh` gets `"required": false` and `"min_version": "2.98"`; drop the `gh-projects.json` entry; add optional `.local/issue-tracker.json` with remedy `run /environment:init in the target repo`. Both `repos.json` remedies become `optional: add the repo's entry to .local/repos.json by hand`.
- [ ] **Step 8: Update `tests/test_local_dir_rule.py`:** the reference file replaces `create-issue` in `SNIPPET_FILES`; list each issues file that names `.local` under the right heading.
- [ ] **Step 9: Run the script for real:** `uv run issues/scripts/gh-issues.py --repo ericfitz/tmi | jq '[.[] | select(.status)] | length'`. Expected: greater than 0.
- [ ] **Step 10: `git add` the new files, then run the five checks.** Expected: all pass.
- [ ] **Step 11: Commit** `feat(issues): file and pick issues wherever the repo tracks them (#66)`

### Task 3: Remove the GitHub metadata cache

**Files:**
- Delete: `issues/scripts/refresh_gh_projects.py`, `issues/hooks/hooks.json`, `tests/test_github_refresh.py`
- Modify: `tests/test_local_dir_rule.py`, `tests/runfiles_structure.py`, `tests/fixtures/exposure/gate_skills.json`, `scripts/install.sh`, `README.md`, `docs/ARCHITECTURE.md`, `issues/.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, generated Codex files

- [ ] **Step 1: Delete the three files.** Run `uv run pytest -q -n auto --dist worksteal`. Expected: failures only in tests that name the refresher; that is the worklist.
- [ ] **Step 2: Remove the refresher from the tests:** `REFRESHER`, `_refresher`, its `READERS`/`MARKERS`/`READERS_BY_FILE` rows and its special case in `test_every_reader_follows_the_rule`; `test_the_refresher_refuses_quietly_where_there_is_no_work_tree`; its row in `runfiles_structure.py`; and in `gate_skills.json` the `refresh-gh` journey, the `service:github-projects` dependency and the row joining them.
- [ ] **Step 3: Reword `scripts/install.sh`** (header, line 50, the `remove_legacy_codex_session_hook` comment, the "replaces them" message, the final note): the refresh hook no longer exists, and old entries are removed because nothing uses them. Keep the removal code, "Review hooks" and the session plugin's `--harness codex` advice.
- [ ] **Step 4: Update the docs and descriptions.** `README.md`: the Codex hook paragraph and the `issues` section. `docs/ARCHITECTURE.md`: the local config row, the `issues` row and the two paragraphs that name the refresher. Both manifests describe `issues` as: `Issue workflow toolkit for GitHub, agentbus or Jira: pick the next issue to work on (backlog) and file detailed issues (create-issue). Use for issue triage and issue filing.` Leave ADRs and older specs alone: they are history.
- [ ] **Step 5: Check nothing is left.** `rg -n --hidden 'gh-projects|refresh_gh_projects|provision-repo-config' -g '!.git' -g '!docs/superpowers' -g '!docs/adr' -g '!HANDOFF.md' .` Expected: only `scripts/install.sh`'s legacy removal, its description in `README.md`, and `tests/test_install_sh.py`. Then `rg -n 'refresher|refresh hook' README.md docs/ARCHITECTURE.md scripts/install.sh`. Expected: no text that says a refresher still exists.
- [ ] **Step 6: Run the five checks.** Expected: all pass.
- [ ] **Step 7: Commit** `refactor(issues): remove the GitHub project cache and its session hook (#66)`

### Final check (main session)

- [ ] In a GitHub repository without a setting, follow the branch's `backlog` read-only. In a scratch repository set to agentbus, follow `create-issue` and `backlog` against a scratch task list. A real test issue on GitHub needs Eric's yes first.

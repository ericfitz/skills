# git:cleanup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A new `git` plugin whose `/git:cleanup` skill finds every worktree, local branch and origin branch in a repo, removes what is proven merged, and labels everything it keeps.

**Architecture:** A stdlib-only CLI, `git/scripts/cleanup.py`, plus two modules in `git/scripts/cleanuplib/`: `inventory.py` (one subprocess runner, the precondition error, discovery into frozen dataclasses) and `classify.py` (merged evidence, activity, dirty and in-progress checks, keep rules into rows). `cleanup.py` holds the CLI, the table renderer and apply. Classification reads the inventory and git; only apply writes.

**Tech Stack:** Python 3.11+ stdlib, git ≥ 2.38, `gh` CLI; pytest with real git repositories in `tmp_path` and a fake `gh` on `PATH`.

**Spec:** `docs/superpowers/specs/2026-12-20-git-cleanup-design.md` (read it; it is the authority on every rule below).

## Global Constraints

- Stdlib only; run as `uv run ${CLAUDE_PLUGIN_ROOT}/scripts/cleanup.py [--target BRANCH]... [--apply [--remote]]`.
- Precondition failures: message names the offending item, exit 2, nothing changed.
- Exit status: 0 success, 1 if any action failed, 2 precondition failure.
- Never `git worktree remove --force`; never delete with a stale tip (re-read local tips; lease remote deletes).
- Age guard: `AGE_GUARD_SECONDS = 24 * 3600`, a module constant in `cleanuplib/classify.py`, marked `# shortcut: fixed 24h guard, add --min-age if a run needs a different window`.
- PR query limit: `PR_LIMIT = 1000` in `cleanuplib/inventory.py`, marked `# shortcut: 1000 PRs, paginate if a repo exceeds it`; print a warning to stderr when exactly `PR_LIMIT` PRs come back.
- Plugin version `0.1.0`; never bump other plugins' versions.
- Exit criteria (CLAUDE.md) all green before the branch is done: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest -q`, `uv run scripts/gen_codex_manifests.py --check`, `bash scripts/verify-marketplace.sh`.

## Review Focus

1. Worktree paths with spaces or non-ASCII characters: parsed from `git worktree list --porcelain -z`, removed correctly (Task 1 and Task 5 tests).
2. Branch names with slashes (`feat/x`), on both local and origin; remote names are the part after `origin/` (Task 1 test).
3. Running from a linked worktree, not the main one: the repo resolves, the current worktree is kept (Task 4 test).
4. A main worktree that is bare (`bare` in porcelain): it is listed as main and kept, never removed (Task 1 and Task 3 tests).
5. A local branch whose upstream is gone but whose tip is merged: deleted, not kept by the `upstream gone` hint (Task 3 test).

---

### Task 1: Plugin scaffold, preconditions and inventory

**Files:**
- Create: `git/.claude-plugin/plugin.json`, `git/requirements.json`, `git/skills/cleanup/SKILL.md`, `git/scripts/cleanup.py` (argparse + preconditions only for now), `git/scripts/cleanuplib/__init__.py`, `git/scripts/cleanuplib/inventory.py`
- Modify: `.claude-plugin/marketplace.json` (entry, category `development`), `scripts/verify-marketplace.sh` (`PLUGINS` entry `"git:development:cleanup"`; `SCRIPTS` entry `"git/scripts/cleanup.py"`), `README.md` (plugin-count sentence; `### git` section), `pyproject.toml` (add `"git/scripts"` to both `extra-paths` and pytest `pythonpath`), Codex manifests via `uv run scripts/gen_codex_manifests.py`
- Test: `tests/gitcleanup_fixture.py` (helper), `tests/test_git_cleanup_inventory.py`

**Interfaces:**
- Produces, `cleanuplib/inventory.py`:
  - `class PreconditionError(Exception)` — message is shown to the user verbatim.
  - `run(cwd: Path, *argv: str, check: bool = True) -> str` — runs `argv` (`"git", ...` or `"gh", ...`), returns stdout text; raises `subprocess.CalledProcessError` when `check` and nonzero.
  - `@dataclass(frozen=True) class Worktree: path: Path; head: str | None; branch: str | None` (short name, no `refs/heads/`) `; locked: bool; prunable: bool; is_main: bool`
  - `@dataclass(frozen=True) class Pr: number: int; state: str` (`OPEN`/`MERGED`/`CLOSED`) `; head_ref: str; head_oid: str`
  - `@dataclass(frozen=True) class Inventory: main_root: Path; current: Path; repo_slug: str; default_branch: str; targets: tuple[str, ...]` (default first, then `--target` values, deduplicated) `; worktrees: tuple[Worktree, ...]; local: dict[str, str]` (name → sha) `; remote: dict[str, str]` (name without `origin/` → sha; excludes `HEAD`) `; upstream: dict[str, tuple[str, bool]]` (local branch → (upstream ref, gone); only branches with an upstream configured) `; prs: tuple[Pr, ...]; protected: frozenset[str]`
  - `check_preconditions(cwd: Path, apply: bool, remote: bool) -> str` — raises `PreconditionError`; order: inside work tree (`git rev-parse --is-inside-work-tree`), `--remote` without `--apply`, `gh auth status`, `origin` remote exists, `gh repo view <git remote get-url origin> --json nameWithOwner --jq .nameWithOwner` succeeds. Returns that slug. (Naming origin's URL keeps gh from picking an `upstream` remote in a fork clone.) Target existence is checked in `collect`, after the fetch.
  - `fetch(cwd: Path) -> None` — `git fetch --prune origin`.
  - `collect(cwd: Path, slug: str, targets: list[str]) -> Inventory` — after fetch; raises `PreconditionError` when `refs/remotes/origin/HEAD` does not resolve (message includes `git remote set-head origin --auto`) or a target has no `refs/remotes/origin/<t>` (message names the target). Protected branches: `gh api --paginate repos/<slug>/branches?protected=true --jq '.[].name'`. PRs: `gh pr list -R <slug> --state all --limit PR_LIMIT --json number,state,headRefName,headRefOid`.

- [ ] **Step 1: Write the fixture helper `tests/gitcleanup_fixture.py`**

`make_fixture(tmp_path) -> Fixture` builds a bare `origin.git` and a clone `work/` with one commit on `main`, pushed, and `origin/HEAD` set (`git remote set-head origin main`). `Fixture` exposes `root: Path` (the clone), `env: dict` (fixed author/committer identity, `GIT_CONFIG_GLOBAL=/dev/null`, `PATH` with the fake `gh` directory first), `git(*args, cwd=None) -> str`, `commit(msg, cwd=None) -> str` (writes a unique file, commits, returns sha), `set_gh(prs: list[dict] = [], protected: list[str] = [], auth_ok: bool = True)`. The fake `gh` is a Python script written into `tmp_path/bin/gh` that answers `auth status` (exit 0 or 1), `repo view <url> --json nameWithOwner --jq .nameWithOwner` (prints `o/r`; records the URL argument it got in `tmp_path/gh-calls.log`), `pr list` (the `prs` JSON), `api` (protected names one per line); any other call exits 3 and prints the argv to stderr.

- [ ] **Step 2: Write failing tests in `tests/test_git_cleanup_inventory.py`**

```python
def test_collect_lists_worktrees_branches_and_remote(tmp_path):
    fx = make_fixture(tmp_path)
    fx.git("branch", "feat/x"); fx.git("push", "-q", "origin", "feat/x")
    wt = tmp_path / "wt dir ü"
    fx.git("worktree", "add", "-q", str(wt), "feat/x")
    fx.set_gh(prs=[{"number": 7, "state": "OPEN", "headRefName": "feat/x", "headRefOid": "abc"}], protected=["main"])
    slug = check_preconditions(fx.root, apply=False, remote=False); fetch(fx.root); inv = collect(fx.root, slug, [])
    assert inv.default_branch == "main" and inv.targets == ("main",)
    assert [w.path for w in inv.worktrees] == [fx.root, wt]
    assert inv.worktrees[0].is_main and inv.worktrees[1].branch == "feat/x"
    assert set(inv.local) == {"main", "feat/x"} and set(inv.remote) == {"main", "feat/x"}
    assert inv.prs[0].number == 7 and inv.protected == frozenset({"main"}) and inv.repo_slug == "o/r"

def test_upstream_detected(tmp_path): ...  # push feat/y with -u → inv.upstream["feat/y"] == ("refs/remotes/origin/feat/y", False); delete it on origin, fetch --prune → (…, True)
def test_gh_repo_view_names_origin(tmp_path): ...  # add an `upstream` remote; check_preconditions → gh-calls.log shows origin's URL
def test_locked_and_prunable_worktrees(tmp_path): ...  # `git worktree lock`; a second worktree whose dir is rm -rf'd → locked True / prunable True
def test_bare_main_worktree_is_main(tmp_path): ...  # clone --bare + `git worktree add`, collect from the linked worktree → worktrees[0].is_main
def test_preconditions_name_the_offender(tmp_path):
    # each: (setup, args, substring in message)
    #   outside a repo → "not inside a git work tree"
    #   remote=True, apply=False → "--remote needs --apply"
    #   set_gh(auth_ok=False) → "gh auth"
    #   collect with targets=["nope"] → "nope"
    #   origin/HEAD deleted (`git remote set-head origin -d`) → "git remote set-head origin --auto"
```

- [ ] **Step 3: Run** `uv run pytest -q tests/test_git_cleanup_inventory.py` — expected: FAIL (`ModuleNotFoundError: cleanuplib`).

- [ ] **Step 4: Implement `inventory.py`, the scaffold files, and `cleanup.py` argparse (`--target` append, `--apply`, `--remote`) calling `check_preconditions` and exiting 2 with the message on `PreconditionError`.**

Worktree parsing: split `--porcelain -z` output on `\0\0` into records and each record on `\0`; the first record is the main worktree. `upstream` from one `git for-each-ref --format=%(refname:short)%00%(upstream)%00%(upstream:track) refs/heads`; gone when the track is `[gone]`. SKILL.md: frontmatter `name: cleanup`, a description that triggers on "clean up worktrees", "delete merged branches", "prune stale branches"; body: run the dry run, show the table verbatim, explain kept rows' hints, ask the user before re-running with `--apply`, ask again separately before adding `--remote`, never pass `--force` or delete anything by hand. Use the bundled-script paragraph style of `dependencies/skills/bump/SKILL.md` (plugin root, `uv run`, `python3` fallback). `requirements.json`: `git` and `gh` required, `GitHub (gh)` auth entry with `gh auth status` / `gh auth login`.

- [ ] **Step 5: Run** the inventory tests (PASS), then all five exit criteria (all green).

- [ ] **Step 6: Commit** `feat(git): git plugin scaffold, preconditions and inventory for git:cleanup`.

### Task 2: Evidence

**Files:**
- Create: `git/scripts/cleanuplib/classify.py` (evidence functions; Task 3 adds the rules)
- Test: `tests/test_git_cleanup_evidence.py`

**Interfaces:**
- Consumes: `Inventory`, `Pr`, `run` (Task 1).
- Produces, `cleanuplib/classify.py`:
  - `target_refs(cwd: Path, targets: tuple[str, ...]) -> list[tuple[str, str]]` — `(target, ref)` pairs: `refs/remotes/origin/<t>` and, when it exists, `refs/heads/<t>`.
  - `merged_evidence(cwd: Path, tip: str, branch: str | None, refs: list[tuple[str, str]], prs: tuple[Pr, ...]) -> str | None` — first match of: `"ancestor of <t>"`, `"PR #<n> merged"` (a `MERGED` PR with `head_ref == branch` and `head_oid == tip`), `"patch-id on <t>"` (`git cherry <ref> <tip>` non-empty and every line starts with `-`).
  - `is_dirty(path: Path) -> bool` — `git status --porcelain` non-empty.
  - `operation_in_progress(path: Path) -> str | None` — the first of `rebase-merge`, `rebase-apply`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_LOG` present in `git -C path rev-parse --absolute-git-dir`.
  - `worktree_activity(path: Path) -> float` — epoch seconds: max of the newest `logs/HEAD` reflog entry time in that worktree's git dir and the `index` mtime; 0.0 when neither exists.
  - `branch_activity(cwd: Path, name: str) -> float` — newest reflog entry of `refs/heads/<name>` (`git reflog show --format=%ct -n1`), else the tip's committer date.

- [ ] **Step 1: Write failing tests**

```python
def test_ancestor(tmp_path):      # feat merged with --no-ff into main and pushed → "ancestor of main"
def test_second_target(tmp_path): # part-2 on origin contains feat, main does not → with targets ("main","part-2") → "ancestor of part-2"
def test_pr_merged_needs_same_tip(tmp_path):
    # feat has 2 commits not on main; prs=[MERGED, head_ref "feat", head_oid == tip] → "PR #5 merged"
    # same PR with head_oid of the earlier commit → None
def test_patch_id(tmp_path):      # cherry-pick feat's single commit onto main, push → "patch-id on main"
def test_unmerged_is_none(tmp_path)
def test_dirty_each_kind(tmp_path):   # staged, unstaged, untracked each → True; an ignored file only → False
def test_operation_in_progress(tmp_path):  # a worktree with a conflicting `git rebase` left in progress → "rebase-merge"; clean → None
def test_activity(tmp_path):      # worktree_activity > 0 and ≥ index mtime; branch_activity of a fresh branch ≈ now (within 60 s)
```

- [ ] **Step 2: Run** `uv run pytest -q tests/test_git_cleanup_evidence.py` — FAIL (import error).
- [ ] **Step 3: Implement** the evidence functions in `classify.py`.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(git): merged evidence, dirty, in-progress and activity checks for git:cleanup`.

### Task 3: Classification

**Files:**
- Modify: `git/scripts/cleanuplib/classify.py`
- Test: `tests/test_git_cleanup_classify.py`

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces, `cleanuplib/classify.py`:
  - `AGE_GUARD_SECONDS = 24 * 3600`
  - `@dataclass class Row: kind: str` (`worktree`/`local`/`remote`) `; name: str` (path for worktrees) `; action: str` (`remove`/`prune`/`keep`/`delete -d`/`delete -D`/`delete remote`) `; reason: str; sha: str | None; outcome: str | None = None`
  - `classify(inv: Inventory, now: float) -> list[Row]` — worktree rows first (porcelain order), then local, then remote (each sorted by name).

Rules: exactly the spec's "Keep rules", "Review hints" and "Actions" sections, with these decisions:
- Reasons for keep, as literal strings: `main worktree`, `current worktree`, `locked`, `operation in progress: <marker>`, `uncommitted changes`, `active within 24h`, `not merged`, `default branch`, `target branch`, `checked out in kept worktree <path>`, `open PR #<n>`, `protected on GitHub`, `local branch kept`.
- Hints are appended to `not merged` as `; ` joined: `PR #<n> closed unmerged` (a `CLOSED` PR with that head), `upstream gone`, `idle <N>d` (floor of days since activity; remote rows use the tip's committer date).
- A merged row's `reason` is its evidence string; a pruned worktree's is `directory missing`.
- A worktree on a branch is removed only if the worktree passes its keep rules and its HEAD has merged evidence; its branch's row then treats it as not checked out.
- `delete -d` when the evidence is `ancestor of …` and the tip is an ancestor of the branch's upstream ref from `inv.upstream` (when configured and not gone) or else of `HEAD` in `inv.current`; otherwise `delete -D`.

- [ ] **Step 1: Write failing tests** (one per rule; build state with the fixture, call `classify(inv, now=time.time() + 30 * 86400)` unless testing the age guard):

```python
def test_worktree_keep_reasons(tmp_path)        # main, current, locked, rebase in progress, untracked file → the literal reasons above
def test_bare_main_kept(tmp_path)               # Review Focus 4: bare main worktree row is keep, "main worktree"
def test_fresh_worktree_on_main_is_kept(tmp_path)  # now=time.time() → "active within 24h"
def test_merged_worktree_and_branch_removed(tmp_path)  # worktree on merged feat → remove + "delete -d"/"delete -D" per the rule
def test_detached_merged_worktree_removed(tmp_path)
def test_prunable(tmp_path)                     # → "prune", "directory missing"
def test_local_keep_reasons(tmp_path)           # default, target, open PR, checked out in kept (dirty) worktree
def test_merged_upstream_gone_branch_deleted(tmp_path)  # Review Focus 5
def test_hints(tmp_path)                        # closed-unmerged PR, upstream gone, idle → reason "not merged; PR #9 closed unmerged; upstream gone; idle 30d"
def test_remote_rules(tmp_path)                 # protected, open PR, kept local of same name, merged → "delete remote"
def test_d_vs_D(tmp_path)                       # merged into main (current HEAD main) → "delete -d"; merged only into part-2 → "delete -D"; patch-id → "delete -D"
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(git): git:cleanup keep rules, review hints and actions`.

### Task 4: Report and dry-run CLI

**Files:**
- Modify: `git/scripts/cleanup.py` (adds `render`)
- Test: `tests/test_git_cleanup_cli.py`

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces: `render(rows: list[Row], applied: bool) -> str` — a left-aligned table with columns `KIND`, `ACTION`, `NAME`, `REASON` (plus `OUTCOME` when `applied`), then `Summary:` and one line per kind with counts per action (`worktree: remove 3, prune 1, keep 40`). `cleanup.py main(argv: list[str] | None = None) -> int` runs: preconditions (slug) → fetch → collect → classify → (apply in Task 5) → print `render` → return exit code.

- [ ] **Step 1: Write failing tests** — run the CLI as a subprocess (`uv run` not needed: `sys.executable git/scripts/cleanup.py`) with `fx.env`:
  - dry run on a fixture with one merged and one unmerged branch prints both rows and `Summary:`, exits 0, and leaves `git for-each-ref` and `git worktree list` output byte-identical;
  - run from a linked worktree (Review Focus 3): exit 0, that worktree's row reads `current worktree`;
  - a precondition failure exits 2 with the message on stderr.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(git): git:cleanup dry-run table and CLI`.

### Task 5: Apply

**Files:**
- Modify: `git/scripts/cleanup.py` (adds `apply`)
- Test: `tests/test_git_cleanup_apply.py`

**Interfaces:**
- Consumes: Tasks 1–4.
- Produces: `apply(inv: Inventory, rows: list[Row], remote: bool) -> None` — sets each acted row's `outcome` in place to `done`, `failed: <git stderr first line>` or `skipped: changed during run`; rows with `keep` get no outcome; remote rows get `skipped: --remote not given` without `remote`. Order: worktree `remove`s, then `git worktree prune` (covers `prune` rows), then local deletes, then remote deletes. Local: re-read `git rev-parse refs/heads/<b>`; mismatch with `row.sha` → skipped. Remote: `git push --force-with-lease=refs/heads/<b>:<sha> origin :refs/heads/<b>`. `main` returns 1 if any outcome starts with `failed`.

- [ ] **Step 1: Write failing tests:**
  - `--apply` removes the merged worktree (path with a space, Review Focus 1), deletes its branch, keeps the unmerged one, leaves origin untouched; outcome column shows `done`;
  - `--apply --remote` deletes the merged branch on origin (`git ls-remote origin` no longer lists it) and keeps a protected one;
  - a local tip moved between classify and apply (call `classify`, commit on the branch, then `apply`) → `skipped: changed during run`, branch still exists;
  - a remote branch moved on origin between classify and apply (push from a second clone) → `failed: …`, branch still on origin, exit 1;
  - a second `--apply` run deletes nothing and exits 0.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS, then all five exit criteria.
- [ ] **Step 5: Commit** `feat(git): git:cleanup apply with tip re-read and leased remote deletes`.

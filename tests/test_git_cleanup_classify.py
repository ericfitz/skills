import subprocess
import time

import pytest
from cleanuplib.classify import classify
from cleanuplib.inventory import check_preconditions, collect, run
from gitcleanup_fixture import make_fixture

LATER = 30 * 86400


def _rows(fx, targets=(), later=LATER):
    slug = check_preconditions(fx.root)
    run(fx.root, "git", "fetch", "--prune", "origin")
    inv = collect(fx.root, slug, list(targets))
    return {(r.kind, r.name): r for r in classify(inv, time.time() + later)}


def _branch(fx, name, push=False):
    fx.git("checkout", "-q", "-b", name)
    tip = fx.commit(name)
    fx.git("checkout", "-q", "main")
    if push:
        fx.git("push", "-q", "-u", "origin", name)
    return tip


def _merge_main(fx, name):
    fx.git("merge", "-q", "--no-ff", "-m", "merge", name)
    fx.git("push", "-q", "origin", "main")


def _action(rows, kind, name):
    r = rows[(kind, str(name))]
    return r.action, r.reason


def test_worktree_keep_reasons(tmp_path):
    fx = make_fixture(tmp_path)
    for n in ("locked", "rebasing", "dirty"):
        fx.git("worktree", "add", "-q", "-b", n, str(tmp_path / n))
    fx.git("worktree", "lock", str(tmp_path / "locked"))
    (tmp_path / "dirty" / "u.txt").write_text("x")
    rb = tmp_path / "rebasing"
    (rb / "c.txt").write_text("a")
    fx.git("add", "c.txt", cwd=rb)
    fx.git("commit", "-q", "-m", "a", cwd=rb)
    (fx.root / "c.txt").write_text("b")
    fx.git("add", "c.txt")
    fx.git("commit", "-q", "-m", "b")
    with pytest.raises(subprocess.CalledProcessError):
        fx.git("rebase", "main", cwd=rb)
    rows = _rows(fx)
    assert _action(rows, "worktree", fx.root) == ("keep", "main worktree")
    assert _action(rows, "worktree", tmp_path / "locked") == ("keep", "locked")
    assert _action(rows, "worktree", rb) == ("keep", "operation in progress: rebase-merge")
    assert _action(rows, "worktree", tmp_path / "dirty") == ("keep", "uncommitted changes")


def test_bare_main_kept(tmp_path):
    fx = make_fixture(tmp_path)
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(tmp_path / "origin.git"), str(bare)], check=True)
    fx.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*", cwd=bare)
    fx.git("fetch", "-q", "origin", cwd=bare)
    fx.git("remote", "set-head", "origin", "main", cwd=bare)
    fx.git("worktree", "add", "-q", str(tmp_path / "wt"), "-b", "feat", cwd=bare)
    wt = tmp_path / "wt"
    slug = check_preconditions(wt)
    run(wt, "git", "fetch", "--prune", "origin")
    inv = collect(wt, slug, [])
    assert inv.worktrees[0].path == bare
    rows = {(r.kind, r.name): r for r in classify(inv, time.time() + LATER)}
    assert _action(rows, "worktree", bare) == ("keep", "main worktree")


def test_fresh_worktree_on_main_is_kept(tmp_path):
    fx = make_fixture(tmp_path)
    wt = tmp_path / "wt"
    fx.git("worktree", "add", "-q", "--detach", str(wt), "main")
    rows = _rows(fx, later=0)
    assert _action(rows, "worktree", wt) == ("keep", "active within 24h")
    assert _action(_rows(fx), "worktree", wt) == ("remove", "ancestor of main")


def test_merged_worktree_and_branch_removed(tmp_path):
    fx = make_fixture(tmp_path)
    _branch(fx, "feat")
    wt = tmp_path / "wt"
    fx.git("worktree", "add", "-q", str(wt), "feat")
    _merge_main(fx, "feat")
    rows = _rows(fx)
    assert _action(rows, "worktree", wt) == ("remove", "ancestor of main")
    assert _action(rows, "local", "feat") == ("delete -d", "ancestor of main")


def test_unmerged_worktree_keeps_branch(tmp_path):
    fx = make_fixture(tmp_path)
    wt = tmp_path / "wt"
    fx.git("worktree", "add", "-q", "-b", "feat", str(wt))
    fx.commit("work", cwd=wt)
    rows = _rows(fx)
    assert _action(rows, "worktree", wt)[0] == "keep"
    assert _action(rows, "local", "feat") == ("keep", f"checked out in kept worktree {wt}")


def test_prunable(tmp_path):
    fx = make_fixture(tmp_path)
    wt = tmp_path / "wt"
    fx.git("worktree", "add", "-q", "-b", "feat", str(wt))
    subprocess.run(["rm", "-rf", str(wt)], check=True)
    assert _action(_rows(fx), "worktree", wt) == ("prune", "directory missing")


def test_local_keep_reasons(tmp_path):
    fx = make_fixture(tmp_path)
    _branch(fx, "part-2", push=True)
    _branch(fx, "pr")
    _branch(fx, "wip")
    wt = tmp_path / "wt"
    fx.git("worktree", "add", "-q", str(wt), "wip")
    (wt / "u.txt").write_text("x")
    fx.set_gh(prs=[{"number": 4, "state": "OPEN", "headRefName": "pr", "headRefOid": "x", "baseRefName": "main"}])
    rows = _rows(fx, targets=["part-2"])
    assert _action(rows, "local", "main") == ("keep", "default branch")
    assert _action(rows, "local", "part-2") == ("keep", "target branch")
    assert _action(rows, "local", "pr") == ("keep", "open PR #4")
    assert _action(rows, "local", "wip") == ("keep", f"checked out in kept worktree {wt}")


def test_local_active_within_24h(tmp_path):
    fx = make_fixture(tmp_path)
    _branch(fx, "feat")
    _merge_main(fx, "feat")
    assert _action(_rows(fx, later=0), "local", "feat") == ("keep", "active within 24h")


def test_merged_upstream_gone_branch_deleted(tmp_path):
    fx = make_fixture(tmp_path)
    _branch(fx, "feat", push=True)
    _merge_main(fx, "feat")
    fx.git("push", "-q", "origin", "--delete", "feat")
    assert _action(_rows(fx), "local", "feat")[0] == "delete -d"


def test_hints(tmp_path):
    fx = make_fixture(tmp_path)
    _branch(fx, "feat", push=True)
    fx.git("push", "-q", "origin", "--delete", "feat")
    fx.set_gh(prs=[{"number": 9, "state": "CLOSED", "headRefName": "feat", "headRefOid": "x", "baseRefName": "main"}])
    reason = _action(_rows(fx), "local", "feat")[1]
    assert reason == "not merged; PR #9 closed unmerged; upstream gone; idle 30d"


def test_remote_rules(tmp_path):
    fx = make_fixture(tmp_path)
    for n in ("prot", "pr", "kept", "merged", "open"):
        _branch(fx, n, push=True)
    _merge_main(fx, "merged")
    fx.git("branch", "-D", "merged", "pr", "prot")
    fx.set_gh(
        prs=[{"number": 3, "state": "OPEN", "headRefName": "pr", "headRefOid": "x", "baseRefName": "main"}],
        protected=["prot"],
    )
    rows = _rows(fx)
    assert _action(rows, "remote", "main") == ("keep", "default branch")
    assert _action(rows, "remote", "prot") == ("keep", "protected on GitHub")
    assert _action(rows, "remote", "pr") == ("keep", "open PR #3")
    assert _action(rows, "remote", "kept") == ("keep", "local branch kept")
    assert _action(rows, "remote", "merged") == ("delete remote", "ancestor of main")


def test_remote_not_merged_hint_uses_commit_date(tmp_path):
    fx = make_fixture(tmp_path)
    _branch(fx, "feat", push=True)
    fx.git("branch", "-D", "feat")
    assert _action(_rows(fx), "remote", "feat") == ("keep", "not merged; idle 30d")


def test_remote_merged_only_into_unpushed_local_main_is_kept(tmp_path):
    fx = make_fixture(tmp_path)
    _branch(fx, "feat", push=True)
    fx.git("merge", "-q", "--no-ff", "-m", "merge", "feat")  # local main only, not pushed
    fx.git("branch", "-D", "feat")
    assert _action(_rows(fx), "remote", "feat") == ("keep", "not merged; idle 30d")


def test_d_vs_D(tmp_path):
    fx = make_fixture(tmp_path)
    a = _branch(fx, "a")
    _branch(fx, "b")
    _branch(fx, "c")
    fx.git("checkout", "-q", "-b", "part-2")
    fx.git("merge", "-q", "--no-ff", "-m", "m", "b")
    fx.git("push", "-q", "origin", "part-2")
    fx.git("checkout", "-q", "main")
    fx.commit("diverge")
    fx.git("cherry-pick", fx.git("rev-parse", "c").strip())
    fx.git("branch", "-f", "c-pick", "HEAD")
    fx.git("branch", "-D", "c")
    fx.git("merge", "-q", "--no-ff", "-m", "m", "a")
    fx.git("push", "-q", "origin", "main")
    assert fx.git("rev-parse", "a").strip() == a
    rows = _rows(fx, targets=["part-2"])
    assert _action(rows, "local", "a") == ("delete -d", "ancestor of main")
    assert _action(rows, "local", "b") == ("delete -D", "ancestor of part-2")


def test_patch_id_and_pr_merged_use_D(tmp_path):
    fx = make_fixture(tmp_path)
    _branch(fx, "pick")
    pr_tip = _branch(fx, "squashed")
    fx.commit("diverge")
    fx.git("cherry-pick", "pick")
    fx.git("push", "-q", "origin", "main")
    fx.set_gh(
        prs=[{"number": 8, "state": "MERGED", "headRefName": "squashed", "headRefOid": pr_tip, "baseRefName": "main"}]
    )
    rows = _rows(fx)
    assert _action(rows, "local", "pick") == ("delete -D", "patch-id on main")
    assert _action(rows, "local", "squashed") == ("delete -D", "PR #8 merged into main")


def test_detached_worktree_not_on_target_is_kept(tmp_path):
    fx = make_fixture(tmp_path)
    tip = _branch(fx, "feat")
    wt = tmp_path / "wt"
    fx.git("worktree", "add", "-q", "--detach", str(wt), tip)
    action, reason = _action(_rows(fx), "worktree", wt)
    assert action == "keep" and reason.startswith("not merged")


def test_upstream_gone_hint_not_on_remote_rows(tmp_path):
    fx = make_fixture(tmp_path)
    _branch(fx, "feat", push=True)
    _merge_main(fx, "feat")  # local feat is merged and will be deleted, so only the remote hint path remains
    _branch(fx, "ahead")
    fx.git("rebase", "-q", "feat", "ahead")
    fx.git("push", "-q", "-f", "origin", "ahead:feat")
    fx.git("push", "-q", "origin", "feat:other")
    fx.git("fetch", "-q", "origin")
    fx.git("branch", "--set-upstream-to=origin/other", "feat")
    fx.git("push", "-q", "origin", "--delete", "other")
    rows = _rows(fx)
    assert _action(rows, "local", "feat")[0].startswith("delete")
    assert rows[("remote", "feat")].reason == "not merged; idle 30d"


def test_untracked_file_keeps_worktree_even_if_config_hides_untracked(tmp_path):
    fx = make_fixture(tmp_path)
    _branch(fx, "feat")
    wt = tmp_path / "wt"
    fx.git("worktree", "add", "-q", str(wt), "feat")
    _merge_main(fx, "feat")
    fx.git("config", "status.showUntrackedFiles", "no")
    (wt / "notes.txt").write_text("x")
    assert _action(_rows(fx), "worktree", wt) == ("keep", "uncommitted changes")


def test_pr_merged_into_a_non_target_is_kept_with_a_hint(tmp_path):
    fx = make_fixture(tmp_path)
    tip = _branch(fx, "feat")
    fx.set_gh(prs=[{"number": 9, "state": "MERGED", "headRefName": "feat", "headRefOid": tip, "baseRefName": "stack"}])
    assert _action(_rows(fx), "local", "feat") == ("keep", "not merged; PR #9 merged into stack; idle 30d")
    fx.git("push", "-q", "origin", "main:stack")
    assert _action(_rows(fx, targets=["stack"]), "local", "feat") == ("delete -D", "PR #9 merged into stack")


def test_unclassifiable_worktree_is_kept_and_the_run_continues(tmp_path, capfd):
    fx = make_fixture(tmp_path)
    orphan = tmp_path / "orphan"
    fx.git("worktree", "add", "-q", "--orphan", "-b", "orph", str(orphan))
    _branch(fx, "feat")
    _merge_main(fx, "feat")
    rows = _rows(fx)
    action, reason = _action(rows, "worktree", orphan)
    assert (action, reason) == ("keep", "could not classify: git rev-list failed")
    assert _action(rows, "local", "feat")[0] == "delete -d"
    assert "fatal:" not in capfd.readouterr().err


def test_remote_branch_under_24h_is_kept(tmp_path):
    fx = make_fixture(tmp_path)
    _branch(fx, "fresh", push=True)
    _merge_main(fx, "fresh")
    fx.git("branch", "-D", "fresh")
    assert _action(_rows(fx, later=0), "remote", "fresh") == ("keep", "active within 24h")
    assert _action(_rows(fx), "remote", "fresh") == ("delete remote", "ancestor of main")


def test_unclassifiable_oserror_keeps_the_item(tmp_path, monkeypatch):
    fx = make_fixture(tmp_path)
    _branch(fx, "feat")

    def boom(*a):
        raise OSError("disk gone")

    monkeypatch.setattr("cleanuplib.classify.branch_activity", boom)
    assert _action(_rows(fx), "local", "feat") == ("keep", "could not classify: OSError failed")

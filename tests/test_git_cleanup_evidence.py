import subprocess
import time
from pathlib import Path

import pytest
from cleanuplib.classify import (
    branch_activity,
    is_dirty,
    merged_evidence,
    operation_in_progress,
    target_refs,
    worktree_activity,
)
from cleanuplib.inventory import Pr
from gitcleanup_fixture import make_fixture


def _feat(fx, n=1):
    fx.git("checkout", "-q", "-b", "feat")
    tips = [fx.commit(f"feat {i}") for i in range(n)]
    fx.git("checkout", "-q", "main")
    return tips


def _evidence(fx, tip, targets=("main",), prs=(), branch="feat"):
    fx.git("fetch", "-q", "origin")
    return merged_evidence(fx.root, tip, branch, target_refs(fx.root, targets), tuple(prs))


def test_ancestor(tmp_path):
    fx = make_fixture(tmp_path)
    (tip,) = _feat(fx)
    fx.git("merge", "-q", "--no-ff", "-m", "merge", "feat")
    fx.git("push", "-q", "origin", "main")
    assert _evidence(fx, tip) == "ancestor of main"


def test_second_target(tmp_path):
    fx = make_fixture(tmp_path)
    (tip,) = _feat(fx)
    fx.git("checkout", "-q", "-b", "part-2")
    fx.git("merge", "-q", "--no-ff", "-m", "merge", "feat")
    fx.git("push", "-q", "origin", "part-2")
    fx.git("checkout", "-q", "main")
    assert _evidence(fx, tip) is None
    assert _evidence(fx, tip, targets=("main", "part-2")) == "ancestor of part-2"


def test_pr_merged_needs_same_tip(tmp_path):
    fx = make_fixture(tmp_path)
    first, tip = _feat(fx, 2)
    merged = Pr(5, "MERGED", "feat", tip, "main")
    assert _evidence(fx, tip, prs=[merged]) == "PR #5 merged into main"
    assert _evidence(fx, tip, prs=[Pr(5, "MERGED", "feat", first, "main")]) is None
    assert _evidence(fx, tip, prs=[Pr(5, "OPEN", "feat", tip, "main")]) is None
    assert _evidence(fx, tip, prs=[Pr(5, "MERGED", "other", tip, "main")]) is None


def test_patch_id(tmp_path):
    fx = make_fixture(tmp_path)
    (tip,) = _feat(fx)
    fx.commit("diverge")
    fx.git("cherry-pick", tip)
    fx.git("push", "-q", "origin", "main")
    assert _evidence(fx, tip) == "patch-id on main"


def test_unmerged_is_none(tmp_path):
    fx = make_fixture(tmp_path)
    (tip,) = _feat(fx)
    assert _evidence(fx, tip) is None


def test_dirty_each_kind(tmp_path):
    fx = make_fixture(tmp_path)
    (fx.root / ".gitignore").write_text("*.log\n")
    fx.git("add", ".gitignore")
    fx.git("commit", "-q", "-m", "ignore")
    (fx.root / "ignored.log").write_text("x")
    assert not is_dirty(fx.root)
    (fx.root / "untracked.txt").write_text("x")
    assert is_dirty(fx.root)
    (fx.root / "untracked.txt").unlink()
    (fx.root / "file-1.txt").write_text("changed")
    assert is_dirty(fx.root)
    fx.git("add", "file-1.txt")
    assert is_dirty(fx.root)


def test_operation_in_progress(tmp_path):
    fx = make_fixture(tmp_path)
    (fx.root / "c.txt").write_text("base")
    fx.git("add", "c.txt")
    fx.git("commit", "-q", "-m", "base")
    fx.git("checkout", "-q", "-b", "side")
    (fx.root / "c.txt").write_text("side")
    fx.git("commit", "-q", "-am", "side")
    fx.git("checkout", "-q", "main")
    (fx.root / "c.txt").write_text("main")
    fx.git("commit", "-q", "-am", "main")
    assert operation_in_progress(fx.root) is None
    fx.git("checkout", "-q", "side")
    with pytest.raises(subprocess.CalledProcessError):
        fx.git("rebase", "main")
    assert operation_in_progress(fx.root) == "rebase-merge"


def test_activity(tmp_path):
    fx = make_fixture(tmp_path)
    wt = tmp_path / "wt"
    fx.git("worktree", "add", "-q", "-b", "feat", str(wt))
    index = fx.git("rev-parse", "--absolute-git-dir", cwd=wt).strip() + "/index"
    activity = worktree_activity(wt)
    assert activity > 0
    if Path(index).exists():
        assert activity >= Path(index).stat().st_mtime
    assert abs(branch_activity(fx.root, "feat") - time.time()) < 60
    assert worktree_activity(tmp_path / "nope") == 0.0


def test_branch_activity_uses_reflog_time_not_commit_date(tmp_path):
    fx = make_fixture(tmp_path)
    fx.env["GIT_COMMITTER_DATE"] = "2020-01-01T00:00:00"
    old = fx.commit("old")
    del fx.env["GIT_COMMITTER_DATE"]
    fx.git("branch", "x", old)
    assert abs(branch_activity(fx.root, "x") - time.time()) < 60


def test_is_dirty_leaves_the_index_alone(tmp_path):
    fx = make_fixture(tmp_path)
    wt = tmp_path / "wt"
    fx.git("worktree", "add", "-q", "-b", "feat", str(wt))
    index = Path(fx.git("rev-parse", "--absolute-git-dir", cwd=wt).strip()) / "index"
    before = index.stat().st_mtime_ns
    time.sleep(0.05)
    is_dirty(wt)
    assert index.stat().st_mtime_ns == before  # a status that refreshed the index would look like activity


def test_pr_merged_into_a_non_target_gives_no_evidence(tmp_path):
    fx = make_fixture(tmp_path)
    (tip,) = _feat(fx)
    assert _evidence(fx, tip, prs=[Pr(5, "MERGED", "feat", tip, "main")]) == "PR #5 merged into main"
    assert _evidence(fx, tip, prs=[Pr(5, "MERGED", "feat", tip, "stack")]) is None


def test_patch_id_is_not_evidence_when_a_merge_commit_may_carry_changes(tmp_path):
    fx = make_fixture(tmp_path)
    fx.git("checkout", "-q", "-b", "x")
    a = fx.commit("a")
    fx.git("checkout", "-q", "-b", "y", "main")
    b = fx.commit("b")
    fx.git("checkout", "-q", "x")
    fx.git("merge", "-q", "--no-ff", "--no-commit", "y")
    (fx.root / "extra.txt").write_text("only in the merge")
    fx.git("add", "extra.txt")
    fx.git("commit", "-q", "-m", "merge y")
    tip = fx.git("rev-parse", "HEAD").strip()
    fx.git("checkout", "-q", "main")
    fx.git("cherry-pick", a, b)
    fx.git("push", "-q", "origin", "main")
    assert _evidence(fx, tip, branch="x") is None

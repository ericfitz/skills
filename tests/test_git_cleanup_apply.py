import shutil
import time

import cleanup
import pytest
from cleanuplib.classify import classify
from cleanuplib.inventory import check_preconditions, collect, run
from gitcleanup_fixture import make_fixture

LATER = 30 * 86400


@pytest.fixture
def fx(tmp_path, monkeypatch):
    fx = make_fixture(tmp_path)
    monkeypatch.chdir(fx.root)
    real = time.time
    monkeypatch.setattr(cleanup.time, "time", lambda: real() + LATER)  # age guard: everything is a month old
    return fx


def _merged(fx, name, push=False):
    """A branch at main's tip: merged by ancestry. With push, origin has it too."""
    fx.git("branch", name)
    if push:
        fx.git("push", "-q", "-u", "origin", name)


def _unmerged(fx, name):
    fx.git("checkout", "-q", "-b", name)
    fx.commit(name)
    fx.git("checkout", "-q", "main")


def _inventory(fx):
    run(fx.root, "git", "fetch", "--prune", "origin")
    return collect(fx.root, check_preconditions(fx.root), [])


def _refs(fx):
    return set(fx.git("for-each-ref", "--format=%(refname:short)", "refs/heads").split())


def _origin(fx):
    return fx.git("ls-remote", "--heads", "origin")


def test_apply_removes_merged_worktree_and_branch_and_keeps_the_rest(fx, capsys):
    wt = fx.base / "wt dir é"
    fx.git("worktree", "add", "-q", "-b", "gone", str(wt))
    _unmerged(fx, "unmerged")
    _merged(fx, "pushed", push=True)
    assert cleanup.main(["--apply"]) == 0
    out = capsys.readouterr().out
    assert not wt.exists() and _refs(fx) == {"main", "unmerged"}
    assert "refs/heads/pushed" in _origin(fx)  # origin untouched without --remote
    assert "OUTCOME" in out and "done" in out and "skipped: --remote not given" in out
    assert cleanup.main(["--apply"]) == 0  # second run: nothing left to delete
    assert " done" not in capsys.readouterr().out


def test_apply_remote_deletes_merged_and_keeps_protected(fx):
    _merged(fx, "feat/x", push=True)
    _merged(fx, "prot", push=True)
    fx.set_gh(protected=["prot"])
    assert cleanup.main(["--apply", "--remote"]) == 0
    origin = _origin(fx)
    assert "refs/heads/feat/x" not in origin and "refs/heads/prot" in origin


def test_local_tip_moved_after_classify_is_skipped(fx):
    _merged(fx, "moving")
    inv = _inventory(fx)
    rows = classify(inv, time.time())
    fx.git("checkout", "-q", "moving")
    fx.commit("late")
    fx.git("checkout", "-q", "main")
    cleanup.apply(inv, rows, remote=False)
    row = next(r for r in rows if r.name == "moving")
    assert row.outcome == "skipped: changed during run" and "moving" in _refs(fx)


def test_remote_tip_moved_after_classify_fails_and_exits_1(fx, capsys):
    _merged(fx, "moved", push=True)
    inv = _inventory(fx)
    rows = classify(inv, time.time())
    other = fx.base / "other"
    fx.git("clone", "-q", str(fx.base / "origin.git"), str(other))
    fx.git("checkout", "-q", "moved", cwd=other)
    fx.commit("elsewhere", cwd=other)
    fx.git("push", "-q", "origin", "moved", cwd=other)
    cleanup.apply(inv, rows, remote=True)
    row = next(r for r in rows if r.kind == "remote" and r.name == "moved")
    assert row.outcome.startswith("failed") and "stale info" in row.outcome and "refs/heads/moved" in _origin(fx)
    assert cleanup.render(rows, applied=True).count("OUTCOME") == 1


def test_branch_d_refusal_is_failed_never_escalated(fx):
    # Merged into a second target only: classify says -D, so craft a -d row whose HEAD check fails.
    _unmerged(fx, "work")
    inv = _inventory(fx)
    rows = classify(inv, time.time())
    row = next(r for r in rows if r.name == "work")
    row.action = "delete -d"  # as if classification had judged it merged into HEAD
    cleanup.apply(inv, rows, remote=False)
    assert row.outcome.startswith("failed") and "work" in _refs(fx)


def test_failed_action_exits_1_and_other_git_errors_exit_2(fx, monkeypatch, capsys):
    wt = fx.base / "locked-later"
    fx.git("worktree", "add", "-q", "-b", "ll", str(wt))
    real = cleanup.classify

    def lock_after_classify(inv, now):
        rows = real(inv, now)
        fx.git("worktree", "lock", str(wt))  # git refuses to remove a locked worktree
        return rows

    monkeypatch.setattr(cleanup, "classify", lock_after_classify)
    assert cleanup.main(["--apply"]) == 1
    assert "failed: " in capsys.readouterr().out and wt.exists()

    def boom(inv, now):
        raise cleanup.subprocess.CalledProcessError(128, ["git", "log"], stderr="fatal: bad object\nmore")

    monkeypatch.setattr(cleanup, "classify", boom)
    assert cleanup.main(["--apply"]) == 2
    assert "error: git log failed: fatal: bad object" in capsys.readouterr().err


def test_apply_prunes_a_missing_worktree_directory(fx, capsys):
    wt = fx.base / "gone"
    fx.git("worktree", "add", "-q", "-b", "gone", str(wt))
    shutil.rmtree(wt)
    assert cleanup.main(["--apply"]) == 0
    assert "prune" in capsys.readouterr().out and str(wt) not in fx.git("worktree", "list", "--porcelain")


def test_branch_named_like_an_option_is_deleted_by_name(fx):
    fx.git("update-ref", "refs/heads/-x", "HEAD")
    assert cleanup.main(["--apply"]) == 0
    assert "-x" not in _refs(fx)


def test_worktree_head_moved_after_classify_is_skipped(fx):
    wt = fx.base / "detached"
    fx.git("worktree", "add", "-q", "--detach", str(wt))
    inv = _inventory(fx)
    rows = classify(inv, time.time())
    row = next(r for r in rows if r.name == str(wt))
    assert row.action == "remove"
    fx.commit("late", cwd=wt)
    cleanup.apply(inv, rows, remote=False)
    assert row.outcome == "skipped: changed during run" and wt.exists()

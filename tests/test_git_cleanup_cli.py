import subprocess
import sys
from pathlib import Path

from gitcleanup_fixture import make_fixture

SCRIPT = Path(__file__).resolve().parent.parent / "git" / "scripts" / "cleanup.py"


def _cli(fx, *args, cwd=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], cwd=cwd or fx.root, env=fx.env, capture_output=True, text=True
    )


def _state(fx):
    return fx.git("for-each-ref", "refs/heads"), fx.git("worktree", "list", "--porcelain")


def _old_branches(fx):
    old = "2020-01-01T00:00:00"
    fx.env.update(GIT_COMMITTER_DATE=old, GIT_AUTHOR_DATE=old)
    fx.git("branch", "merged")
    fx.git("checkout", "-q", "-b", "unmerged")
    fx.commit("work")
    fx.git("checkout", "-q", "main")


def test_dry_run_prints_rows_and_changes_nothing(tmp_path):
    fx = make_fixture(tmp_path)
    _old_branches(fx)
    before = _state(fx)
    result = _cli(fx)
    assert result.returncode == 0, result.stderr
    assert "KIND" in result.stdout and "OUTCOME" not in result.stdout and "Summary:" in result.stdout
    rows = {name: line for line in result.stdout.splitlines() for name in ("merged", "unmerged") if f" {name} " in line}
    assert "keep" in rows["unmerged"] and "not merged" in rows["unmerged"]
    assert "delete -d" in rows["merged"] and "ancestor of main" in rows["merged"]
    assert "local: delete -d 1, keep 2" in result.stdout and "worktree: keep 1" in result.stdout
    assert _state(fx) == before


def test_run_from_linked_worktree_keeps_it(tmp_path):
    fx = make_fixture(tmp_path)
    linked = tmp_path / "linked"
    fx.git("worktree", "add", "-q", "-b", "side", str(linked))
    result = _cli(fx, cwd=linked)
    assert result.returncode == 0, result.stderr
    assert any(str(linked) in line and "current worktree" in line for line in result.stdout.splitlines())


def test_precondition_failure_exits_2(tmp_path):
    fx = make_fixture(tmp_path)
    result = _cli(fx, "--remote")
    assert result.returncode == 2 and "--remote needs --apply" in result.stderr and result.stdout == ""


def test_outside_a_work_tree_exits_2(tmp_path):
    fx = make_fixture(tmp_path)
    plain = tmp_path / "plain"
    plain.mkdir()
    result = _cli(fx, cwd=plain)
    assert result.returncode == 2 and "not inside a git work tree" in result.stderr


def test_gh_failure_exits_2_naming_the_command(tmp_path):
    fx = make_fixture(tmp_path)
    fx.set_gh(pr_list_fails=True)
    result = _cli(fx)
    assert result.returncode == 2 and "gh pr list" in result.stderr and "network down" in result.stderr


def test_gh_not_logged_in_exits_2_naming_gh(tmp_path):
    fx = make_fixture(tmp_path)
    fx.set_gh(auth_ok=False)
    result = _cli(fx)
    assert result.returncode == 2 and "gh is missing or not logged in" in result.stderr


def test_missing_target_exits_2_naming_it(tmp_path):
    fx = make_fixture(tmp_path)
    result = _cli(fx, "--target", "nope")
    assert result.returncode == 2 and "target branch nope does not exist on origin" in result.stderr

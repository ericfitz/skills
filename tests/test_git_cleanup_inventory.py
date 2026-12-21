import shutil
import subprocess

import pytest
from cleanuplib.inventory import PR_LIMIT, PreconditionError, check_preconditions, collect, fetch
from gitcleanup_fixture import make_fixture


def _inventory(fx, targets=()):
    slug = check_preconditions(fx.root, apply=False, remote=False)
    fetch(fx.root)
    return collect(fx.root, slug, list(targets))


def test_collect_lists_worktrees_branches_and_remote(tmp_path):
    fx = make_fixture(tmp_path)
    fx.git("branch", "feat/x")
    fx.git("push", "-q", "origin", "feat/x")
    wt = tmp_path / "wt dir ü"
    fx.git("worktree", "add", "-q", str(wt), "feat/x")
    fx.set_gh(
        prs=[{"number": 7, "state": "OPEN", "headRefName": "feat/x", "headRefOid": "abc", "baseRefName": "main"}],
        protected=["main"],
    )
    inv = _inventory(fx)
    assert inv.default_branch == "main" and inv.targets == ("main",)
    assert [w.path for w in inv.worktrees] == [fx.root, wt]
    assert inv.worktrees[0].is_main and inv.worktrees[1].branch == "feat/x"
    assert set(inv.local) == {"main", "feat/x"} and set(inv.remote) == {"main", "feat/x"}
    assert inv.prs[0].number == 7 and inv.protected == frozenset({"main"}) and inv.repo_slug == "o/r"


def test_targets_dedup_default_first(tmp_path):
    fx = make_fixture(tmp_path)
    fx.git("push", "-q", "origin", "main:part-2")
    assert _inventory(fx, ["part-2", "main", "part-2"]).targets == ("main", "part-2")


def test_upstream_detected(tmp_path):
    fx = make_fixture(tmp_path)
    fx.git("branch", "feat/y")
    fx.git("push", "-q", "-u", "origin", "feat/y")
    assert _inventory(fx).upstream["feat/y"] == ("refs/remotes/origin/feat/y", False)
    fx.git("push", "-q", "origin", "--delete", "feat/y")
    assert _inventory(fx).upstream["feat/y"] == ("refs/remotes/origin/feat/y", True)


def test_gh_repo_view_names_origin(tmp_path):
    fx = make_fixture(tmp_path)
    other = tmp_path / "other.git"
    subprocess.run(["git", "init", "-q", "--bare", str(other)], check=True)
    fx.git("remote", "add", "upstream", str(other))
    check_preconditions(fx.root, apply=False, remote=False)
    calls = (tmp_path / "gh-calls.log").read_text().split()
    assert calls == [str(tmp_path / "origin.git")]


def test_locked_and_prunable_worktrees(tmp_path):
    fx = make_fixture(tmp_path)
    locked, gone = tmp_path / "locked", tmp_path / "gone"
    fx.git("worktree", "add", "-q", "-b", "a", str(locked))
    fx.git("worktree", "add", "-q", "-b", "b", str(gone))
    fx.git("worktree", "lock", str(locked))
    shutil.rmtree(gone)
    by_path = {w.path: w for w in _inventory(fx).worktrees}
    assert by_path[locked].locked and not by_path[locked].prunable
    assert by_path[gone].prunable and not by_path[gone].locked


def test_bare_main_worktree_is_main(tmp_path):
    fx = make_fixture(tmp_path)
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(tmp_path / "origin.git"), str(bare)], env=fx.env, check=True)
    linked = tmp_path / "linked"
    fx.git("worktree", "add", "-q", str(linked), "main", cwd=bare)
    fx.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*", cwd=bare)
    fx.git("fetch", "-q", "origin", cwd=bare)
    fx.git("remote", "set-head", "origin", "main", cwd=bare)
    slug = check_preconditions(linked, apply=False, remote=False)
    inv = collect(linked, slug, [])
    assert inv.worktrees[0].path == bare and inv.worktrees[0].is_main and inv.worktrees[0].branch is None
    assert inv.main_root == bare and inv.current == linked


@pytest.mark.parametrize(
    "case,message",
    [
        ("outside", "not inside a git work tree"),
        ("remote", "--remote needs --apply"),
        ("auth", "gh auth"),
        ("target", "nope"),
        ("head", "git remote set-head origin --auto"),
    ],
)
def test_preconditions_name_the_offender(tmp_path, case, message):
    fx = make_fixture(tmp_path)
    with pytest.raises(PreconditionError, match=message):
        if case == "outside":
            plain = tmp_path / "plain"
            plain.mkdir()
            check_preconditions(plain, apply=False, remote=False)
        elif case == "remote":
            check_preconditions(fx.root, apply=False, remote=True)
        elif case == "auth":
            fx.set_gh(auth_ok=False)
            check_preconditions(fx.root, apply=False, remote=False)
        elif case == "target":
            _inventory(fx, ["nope"])
        else:
            fx.git("remote", "set-head", "origin", "-d")
            fx.git("config", "remote.origin.followRemoteHEAD", "never")  # git >= 2.48 fetch would recreate it
            _inventory(fx)


def test_gh_failure_is_a_precondition_error(tmp_path):
    fx = make_fixture(tmp_path)
    fx.set_gh(pr_list_fails=True)
    with pytest.raises(PreconditionError, match=r"gh pr list.*network down"):
        _inventory(fx)


def test_dangling_origin_head_gets_the_set_head_hint(tmp_path):
    fx = make_fixture(tmp_path)
    fx.git("push", "-q", "origin", "main:gone")
    fx.git("fetch", "-q", "origin")
    fx.git("remote", "set-head", "origin", "gone")
    fx.git("push", "-q", "origin", "--delete", "gone")
    fx.git("config", "remote.origin.followRemoteHEAD", "never")
    with pytest.raises(PreconditionError, match="git remote set-head origin --auto"):
        _inventory(fx)


def test_pr_limit_warns_on_stderr(tmp_path, capsys):
    fx = make_fixture(tmp_path)
    prs = [
        {"number": n, "state": "MERGED", "headRefName": f"b{n}", "headRefOid": "0", "baseRefName": "main"}
        for n in range(PR_LIMIT)
    ]
    fx.set_gh(prs=prs)
    _inventory(fx)
    assert f"exactly {PR_LIMIT} PRs" in capsys.readouterr().err

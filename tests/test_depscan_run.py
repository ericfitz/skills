# tests/test_depscan_run.py
"""Git-ignored excludes, --ref snapshots shared per commit, and the run's scan file (#156)."""

import errno
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import depscanlib.run as scanrun
import pytest
import runfiles
from depscanlib.report import build_scan
from pipeline_fixtures import elsewhere, open_run, script
from repobuilder import build_repo, git_commit_all, git_init


def committed_repo(tmp):
    """A git repo with one committed manifest, an ignored build dir holding a
    manifest of its own, and one untracked file."""
    root = git_init(
        build_repo(
            Path(tmp) / "repo",
            {
                ".gitignore": "junk/\nbin/app\n",
                "requirements.txt": "flask==3.0\n",
            },
        )
    )
    git_commit_all(root)
    build_repo(
        root,
        {
            "junk/requirements.txt": "stale==1.0\n",
            "bin/app": "binary\n",
            "untracked.py": "import os\n",
        },
    )
    return root


class TestIgnored(unittest.TestCase):
    def test_git_ignored_paths_are_listed_without_trailing_slash(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan = build_scan(committed_repo(tmp))
            self.assertEqual(scan["ignored"], ["bin", "junk"])

    def test_syft_excludes_combine_glob_names_and_root_anchored_ignores(self):
        """syft only matches globs: bare names become **/<name>, repo-relative
        ignored paths become ./<path>. Computed here so no skill re-derives it."""
        with tempfile.TemporaryDirectory() as tmp:
            excludes = build_scan(committed_repo(tmp))["syft_excludes"]
            self.assertIn("**/node_modules", excludes)
            self.assertIn("./junk", excludes)
            self.assertIn("./bin", excludes)

    def test_non_git_target_has_no_ignored_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan = build_scan(build_repo(tmp, {"app.py": "x = 1\n"}))
            self.assertEqual(scan["ignored"], [])
            self.assertIsNone(scan["ref"])


def linked_repo(tmp):
    """A committed repo holding one safe link and three unsafe ones."""
    outside = build_repo(Path(tmp) / "outside", {"secret.txt": "API_KEY=x\n"})
    root = git_init(build_repo(Path(tmp) / "repo", {"app.py": "x = 1\n"}))
    (root / "inside.py").symlink_to("app.py")
    (root / "escape.txt").symlink_to("../outside/secret.txt")
    (root / "absolute.txt").symlink_to(outside / "secret.txt")
    (root / "absolute-inside.py").symlink_to(root / "app.py")
    git_commit_all(root)
    return root


class TestSymlinks(unittest.TestCase):
    """Only relative links that stay inside the repo are followed; anything
    else is treated as hostile and never read."""

    def test_unsafe_links_are_listed_and_not_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan = build_scan(linked_repo(tmp))
            self.assertEqual(scan["unsafe_links"], ["absolute-inside.py", "absolute.txt", "escape.txt"])
            self.assertEqual(scan["coverage"]["files_scanned"], 2)
            self.assertNotIn("API_KEY", json.dumps(scan["findings"]))

    def test_snapshot_reports_the_links_it_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = linked_repo(tmp)
            prepared = scanrun.prepare(runfiles.open_run(root, skill="discover:package", ref="HEAD"))
            self.assertTrue((prepared.scan_root / "inside.py").is_symlink())
            self.assertEqual(list(prepared.refused), ["absolute-inside.py", "absolute.txt", "escape.txt"])
            scan = build_scan(prepared.scan_root, target=root, refused=prepared.refused)
            self.assertEqual(scan["unsafe_links"], list(prepared.refused))


def depscan(run_id, *extra, cwd):
    return script("discover", "depscan.py", "--run", run_id, *extra, cwd=cwd)


def scan_of(run):
    return json.loads(next(Path(run["directory"]).glob("depscan.*.json")).read_text())


@pytest.fixture
def repo(tmp_path):
    return committed_repo(tmp_path)


def test_depscan_writes_the_runs_scan_and_prints_its_path(repo, tmp_path):
    cwd = elsewhere(tmp_path)
    run = open_run(repo, cwd)
    done = depscan(run["run_id"], cwd=cwd)
    assert done.returncode == 0, done.stderr
    path = Path(run["directory"]) / f"depscan.{run['run_id']}.json"
    assert done.stdout.strip() == str(path)
    scan = json.loads(path.read_text())
    assert (scan["run_id"], scan["target"], scan["ref"]) == (run["run_id"], str(repo.resolve()), None)
    assert not list(cwd.iterdir())


def test_depscan_takes_target_and_ref_from_the_manifest(repo, tmp_path):
    cwd = elsewhere(tmp_path)
    run = open_run(repo, cwd)
    done = depscan(run["run_id"], str(repo), cwd=cwd)
    assert done.returncode == 2
    assert "error" in json.loads(done.stderr)
    assert not list(Path(run["directory"]).glob("depscan.*"))


@pytest.mark.parametrize("flags", [["--write"], ["--ref", "main"], ["--run"], ["--run", "latest"]])
def test_write_and_ref_flags_are_gone(flags, repo, tmp_path):
    done = script("discover", "depscan.py", str(repo), *flags, cwd=elsewhere(tmp_path))
    assert done.returncode == 2
    assert "error" in json.loads(done.stderr)


def test_stdout_mode_writes_nothing(repo, tmp_path):
    done = script("discover", "depscan.py", str(repo), cwd=elsewhere(tmp_path))
    assert done.returncode == 0, done.stderr
    scan = json.loads(done.stdout)
    assert scan["target"] == str(repo.resolve()) and "run_id" not in scan
    assert not runfiles.default_root().exists()
    assert not list(elsewhere(tmp_path).iterdir())


def test_stdout_mode_defaults_to_the_git_top_level(repo, tmp_path):
    (repo / "sub").mkdir()
    done = script("discover", "depscan.py", cwd=repo / "sub")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["target"] == str(repo.resolve())


def test_a_ref_run_scans_the_commits_snapshot(repo, tmp_path):
    cwd = elsewhere(tmp_path)
    run = open_run(repo, cwd, "--ref", "HEAD")
    done = depscan(run["run_id"], cwd=cwd)
    assert done.returncode == 0, done.stderr
    scan = scan_of(run)
    commit = scan["ref"]["commit"]
    snapshot = runfiles.default_root() / "snapshots" / commit
    assert scan["scan_root"] == str(snapshot) == run["scan_root"]
    assert scan["coverage"]["files_scanned"] == 2  # .gitignore and requirements.txt; the dirty files are not there
    assert not os.access(snapshot, os.W_OK)
    assert not os.access(snapshot / "requirements.txt", os.W_OK)


def test_a_snapshot_is_fresh_for_the_retention_floor(repo):
    run = runfiles.open_run(repo, skill="discover:package", ref="HEAD")
    old = 1_000_000_000
    os.utime(repo / "requirements.txt", (old, old))
    snapshot = scanrun.prepare(run).scan_root
    assert runfiles._newest_change(snapshot) > old + 10**8


def test_two_runs_of_one_commit_share_one_snapshot(repo, monkeypatch):
    first = runfiles.open_run(repo, skill="discover:package", ref="HEAD")
    second = runfiles.open_run(repo, skill="discover:service", ref="HEAD")
    one = scanrun.prepare(first)

    def forbidden(*_args):
        raise AssertionError("the second run extracted again")

    monkeypatch.setattr(scanrun, "_extract", forbidden)
    two = scanrun.prepare(second)
    assert one.scan_root == two.scan_root
    assert [p.name for p in (runfiles.default_root() / "snapshots").iterdir()] == [first.ref["commit"]]


def test_a_lost_extraction_race_uses_the_winners_tree(repo, monkeypatch):
    run = runfiles.open_run(repo, skill="discover:package", ref="HEAD")
    snapshots = runfiles.default_root() / "snapshots"

    def lose(source, destination):
        winner = Path(destination)
        winner.mkdir(parents=True)
        (winner / "winner.txt").write_text("won\n")
        (winner / ".git").mkdir()
        (winner / ".git" / scanrun.REFUSED_NAME).write_text("[]")
        raise OSError(errno.ENOTEMPTY, "Directory not empty")

    with monkeypatch.context() as patched:
        patched.setattr(scanrun.os, "rename", lose)
        prepared = scanrun.prepare(run)
    assert (prepared.scan_root / "winner.txt").is_file()
    assert [p.name for p in snapshots.iterdir()] == [run.ref["commit"]]


def test_a_failed_extraction_leaves_nothing_and_the_next_run_extracts(repo, monkeypatch):
    run = runfiles.open_run(repo, skill="discover:package", ref="HEAD")

    def broken(*_args, **_kwargs):
        raise OSError(errno.EIO, "disk")

    with monkeypatch.context() as patched:
        patched.setattr(scanrun.os, "rename", broken)
        with pytest.raises(OSError):
            scanrun.prepare(run)
    assert list((runfiles.default_root() / "snapshots").iterdir()) == []
    assert (scanrun.prepare(run).scan_root / "requirements.txt").is_file()


def test_a_snapshot_without_its_record_is_refused(repo):
    run = runfiles.open_run(repo, skill="discover:package", ref="HEAD")
    snapshot = scanrun.prepare(run).scan_root
    os.chmod(snapshot / ".git", 0o700)
    (snapshot / ".git" / scanrun.REFUSED_NAME).unlink()
    with pytest.raises(scanrun.RefError, match="remove"):
        scanrun.prepare(run)


def test_refused_links_are_in_the_scans_unsafe_links(tmp_path):
    cwd = elsewhere(tmp_path)
    root = linked_repo(tmp_path)
    run = open_run(root, cwd, "--ref", "HEAD")
    done = depscan(run["run_id"], cwd=cwd)
    assert done.returncode == 0, done.stderr
    assert scan_of(run)["unsafe_links"] == ["absolute-inside.py", "absolute.txt", "escape.txt"]
    assert not [p for p in Path(run["directory"]).iterdir() if "refused" in p.name]


def test_a_second_depscan_in_one_run_needs_force(repo, tmp_path):
    cwd = elsewhere(tmp_path)
    run = open_run(repo, cwd)
    assert depscan(run["run_id"], cwd=cwd).returncode == 0
    first = scan_of(run)["coverage"]["files_scanned"]
    again = depscan(run["run_id"], cwd=cwd)
    assert again.returncode == 2
    assert "force" in json.loads(again.stderr)["error"]
    (repo / "extra.py").write_text("import os\n")
    forced = depscan(run["run_id"], "--force", cwd=cwd)
    assert forced.returncode == 0, forced.stderr
    assert scan_of(run)["coverage"]["files_scanned"] == first + 1


def test_an_unknown_run_is_one_json_error(repo, tmp_path):
    done = depscan("20261206T141503Z-3fa9c1", cwd=elsewhere(tmp_path))
    assert done.returncode == 2
    assert "error" in json.loads(done.stderr)
    assert not runfiles.default_root().exists()


def test_working_tree_run_scans_the_repo_itself(repo):
    prepared = scanrun.prepare(runfiles.open_run(repo, skill="discover:package"))
    assert prepared.scan_root == repo.resolve()
    assert tuple(prepared.refused) == ()


def test_a_committed_absolute_symlink_is_skipped_not_fatal(repo):
    (repo / "escape.json").symlink_to("/etc/hosts")
    git_commit_all(repo, "link")
    prepared = scanrun.prepare(runfiles.open_run(repo, skill="discover:package", ref="HEAD"))
    assert (prepared.scan_root / "requirements.txt").is_file()
    assert not (prepared.scan_root / "escape.json").exists()
    assert prepared.refused == ("escape.json",)


class TestScanOfSnapshot(unittest.TestCase):
    def test_target_stays_the_repo_and_ref_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = committed_repo(tmp)
            run = runfiles.open_run(root, skill="discover:package", ref="HEAD")
            prepared = scanrun.prepare(run)
            scan = build_scan(prepared.scan_root, target=root, ref=run.ref, run_id=run.run_id)
            self.assertEqual(scan["target"], str(root.resolve()))
            self.assertEqual(scan["scan_root"], str(prepared.scan_root))
            self.assertEqual(scan["ref"], run.ref)
            self.assertEqual(scan["run_id"], run.run_id)
            self.assertEqual(scan["coverage"]["files_scanned"], 2)


if __name__ == "__main__":
    unittest.main()

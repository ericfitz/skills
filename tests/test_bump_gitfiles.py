import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from bumplib.gitfiles import changed_files, repo_toplevel
from repobuilder import QUIET_GIT

GIT_ENV = {
    **QUIET_GIT,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@t",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@t",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00",
    "HOME": "/dev/null",
    "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
}


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, check=True, capture_output=True)


class TestChangedFiles(unittest.TestCase):
    """apply must report the files git actually saw change, not a hardcoded list."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        _git(self.root, "init", "-q")
        (self.root / "go.mod").write_text("module x\n")
        (self.root / "go.sum").write_text("")
        _git(self.root, "add", "go.mod", "go.sum")
        _git(self.root, "commit", "-qm", "init")

    def test_reports_only_the_candidates_that_changed(self):
        (self.root / "go.mod").write_text("module x\nrequire y v1.0.0\n")
        self.assertEqual(changed_files(["go.mod", "go.sum"], cwd=self.root), ["go.mod"])

    def test_untracked_candidate_counts_as_changed(self):
        (self.root / "uv.lock").write_text("x")
        self.assertEqual(changed_files(["pyproject.toml", "uv.lock"], cwd=self.root), ["uv.lock"])

    def test_clean_tree_reports_nothing(self):
        self.assertEqual(changed_files(["go.mod", "go.sum"], cwd=self.root), [])

    def _commit_vendor(self):
        (self.root / "vendor").mkdir()
        (self.root / "vendor" / "modules.txt").write_text("# a\n")
        _git(self.root, "add", "vendor")
        _git(self.root, "commit", "-qm", "vendor")

    def test_a_directory_candidate_is_kept_when_a_tracked_file_under_it_changed(self):
        self._commit_vendor()
        (self.root / "vendor" / "modules.txt").write_text("# b\n")
        self.assertEqual(changed_files(["go.mod", "vendor/"], cwd=self.root), ["vendor/"])

    def test_a_directory_candidate_is_kept_for_an_untracked_file_under_it(self):
        self._commit_vendor()
        (self.root / "vendor" / "new").mkdir()
        (self.root / "vendor" / "new" / "x.go").write_text("package x\n")
        self.assertEqual(changed_files(["vendor/"], cwd=self.root), ["vendor/"])

    def test_a_directory_candidate_is_dropped_when_nothing_under_it_changed(self):
        self._commit_vendor()
        self.assertEqual(changed_files(["go.mod", "vendor/"], cwd=self.root), [])

    def test_a_sibling_with_the_same_prefix_does_not_count(self):
        self._commit_vendor()
        (self.root / "vendor-other").mkdir()
        (self.root / "vendor-other" / "x").write_text("x")
        self.assertEqual(changed_files(["vendor/"], cwd=self.root), [])

    def test_the_directory_match_is_by_whole_path_component(self):
        # git's own pathspec already filters a sibling out, so stub git: the prefix test in
        # changed_files must not treat "vendor-other/x" as lying under "vendor/".
        def stub(status):
            def fake(cmd, **kw):
                out = {"--show-toplevel": "/repo\n", "--show-prefix": ""}.get(cmd[-1], status)
                return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

            return fake

        with mock.patch("bumplib.gitfiles.subprocess.run", side_effect=stub(" M vendor-other/x\0 M vendor/y\0")):
            self.assertEqual(changed_files(["vendor/"], cwd="."), ["vendor/"])
        with mock.patch("bumplib.gitfiles.subprocess.run", side_effect=stub(" M vendor-other/x\0")):
            self.assertEqual(changed_files(["vendor/", "vendor-other/x"], cwd="."), ["vendor-other/x"])

    def test_a_renamed_candidate_and_its_origin_both_count(self):
        (self.root / "my go.sum").write_text("")
        _git(self.root, "add", "my go.sum")
        _git(self.root, "commit", "-qm", "spaced")
        _git(self.root, "mv", "my go.sum", "go.sum.new")
        self.assertEqual(
            changed_files(["my go.sum", "go.sum.new", "go.mod"], cwd=self.root), ["my go.sum", "go.sum.new"]
        )

    def test_a_path_git_would_quote_is_matched_verbatim(self):
        (self.root / "caf\u00e9.lock").write_text("x")
        self.assertEqual(changed_files(["caf\u00e9.lock"], cwd=self.root), ["caf\u00e9.lock"])

    def test_the_error_names_the_candidates_and_the_step_error(self):
        with self.assertRaises(RuntimeError) as ctx:
            changed_files(["go.mod", "../outside/go.mod"], cwd=self.root, context="go get x: boom")
        self.assertIn("working tree may already be modified", str(ctx.exception))
        self.assertIn("../outside/go.mod", str(ctx.exception))
        self.assertIn("go get x: boom", str(ctx.exception))

    def test_a_git_failure_that_is_not_a_missing_repository_raises(self):
        err = subprocess.CalledProcessError(128, "git", stderr="fatal: detected dubious ownership")
        with (
            mock.patch("bumplib.gitfiles.subprocess.run", side_effect=err),
            self.assertRaisesRegex(RuntimeError, "dubious ownership"),
        ):
            repo_toplevel(".")

    def test_a_dot_slash_candidate_is_normalized(self):
        self._commit_vendor()
        (self.root / "vendor" / "modules.txt").write_text("changed\n")
        self.assertEqual(changed_files(["./vendor/", "./go.mod"], cwd=self.root), ["./vendor/"])

    def test_non_repo_falls_back_to_candidates(self):
        with TemporaryDirectory() as plain:
            self.assertEqual(changed_files(["a", "b"], cwd=plain), ["a", "b"])

    def test_a_failing_git_status_inside_a_repo_raises_instead_of_returning_candidates(self):
        # A path outside the repository makes `git status` fail; that must not read as
        # "every candidate changed".
        with self.assertRaisesRegex(RuntimeError, "git status failed"):
            changed_files(["go.mod", "../outside/go.mod"], cwd=self.root)

    def test_subdirectory_cwd_resolves_repo_root_relative_paths(self):
        nested = self.root / "writing" / "skills" / "boring"
        nested.mkdir(parents=True)
        (nested / "uv.lock").write_text("x")
        self.assertEqual(changed_files(["uv.lock"], cwd=nested), ["uv.lock"])


if __name__ == "__main__":
    unittest.main()

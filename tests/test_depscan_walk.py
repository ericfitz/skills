# tests/test_depscan_walk.py
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from depscanlib.files import classify_files
from repowalk import EXCLUDE_DIRS, _split_git_z, read_text, walk_repo
from planted_fixture import plant_bare_shape
from repobuilder import build_repo, git_commit_all, git_init


class TestWalkRepo(unittest.TestCase):
    def test_lists_files_relative_and_sorted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"b.py": "x = 1\n", "a.py": "y = 2\n", "pkg/c.py": "z = 3\n"})
            files, method = walk_repo(root)
            self.assertEqual(files, ["a.py", "b.py", "pkg/c.py"])
            self.assertEqual(method, "walk")

    def test_excludes_vendored_and_installed_trees(self):
        """D7: an unscoped scan of this repo reported 270 packages against 2
        declared deps, 188 of them from a nested virtualenv."""
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(
                tmp,
                {
                    "app.py": "x = 1\n",
                    "node_modules/left-pad/index.js": "//\n",
                    ".venv/lib/python3.11/site-packages/thing.py": "x = 1\n",
                    "sub/.venv/lib/other.py": "x = 1\n",
                    "vendor/lib/thing.go": "package lib\n",
                    "dist/bundle.js": "//\n",
                },
            )
            files, _ = walk_repo(root)
            self.assertEqual(files, ["app.py"])

    def test_uses_git_listing_and_honors_gitignore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {".gitignore": "ignored.txt\n", "app.py": "x = 1\n", "ignored.txt": "x\n"})
            git_init(root)
            files, method = walk_repo(root)
            self.assertEqual(method, "git")
            self.assertIn("app.py", files)
            self.assertNotIn("ignored.txt", files)

    def test_git_listing_still_filters_excluded_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"app.py": "x = 1\n", "vendor/lib/thing.go": "package lib\n"})
            git_init(root)
            git_commit_all(root)
            files, method = walk_repo(root)
            self.assertEqual(method, "git")
            self.assertEqual(files, ["app.py"])

    def test_leaves_out_run_databases_in_both_listings(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = {"app.py": "x\n", ".local/runs/run.x.db": "x", ".local/openapi/config.yaml": "a: 1\n"}
            root = build_repo(tmp, files)
            expected = [".local/openapi/config.yaml", "app.py"]
            self.assertEqual(walk_repo(root), (expected, "walk"))
            git_init(root)
            self.assertEqual(walk_repo(root), (expected, "git"))

    def test_leaves_out_only_the_top_levels_run_databases(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = {".local/runs/run.x.db": "x", "sub/.local/runs/kept.yaml": "a: 1\n"}
            root = build_repo(tmp, files)
            self.assertEqual(walk_repo(root)[0], ["sub/.local/runs/kept.yaml"])
            git_init(root)
            self.assertEqual(walk_repo(root)[0], ["sub/.local/runs/kept.yaml"])

    def test_a_subdirectory_shaped_like_a_repository_runs_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(Path(tmp) / "repo", {"app.py": "x\n"})
            git_init(root)
            ran = plant_bare_shape(root / "sub", Path(tmp))
            with contextlib.redirect_stderr(io.StringIO()) as err:
                files, method = walk_repo(root / "sub")
            self.assertIn("ignored ones included", json.loads(err.getvalue())["note"])
            self.assertFalse(ran.exists())
            self.assertEqual(method, "walk")  # git refuses it, and the listing says so
            self.assertIn("HEAD", files)

    def test_a_listing_git_timed_out_on_says_ignored_files_are_in_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {".gitignore": "secret.env\n", "secret.env": "A=1\n"})
            git_init(root)
            slow = mock.patch("repowalk.subprocess.run", side_effect=subprocess.TimeoutExpired("git", 30))
            with slow, contextlib.redirect_stderr(io.StringIO()) as err:
                files, _ = walk_repo(root)
            self.assertIn("secret.env", files)
            self.assertIn("ignored ones included", json.loads(err.getvalue())["note"])

    def test_a_directory_in_no_repository_is_walked_without_a_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stderr(io.StringIO()) as err:
                walk_repo(build_repo(tmp, {"a.py": "x\n"}))
            self.assertEqual(err.getvalue(), "")

    def test_exclude_dirs_covers_the_trees_syft_would_otherwise_catalogue(self):
        for name in (".venv", "venv", "node_modules", "vendor", "site-packages", "dist", ".git"):
            with self.subTest(directory=name):
                self.assertIn(name, EXCLUDE_DIRS)

    def test_git_listing_preserves_non_ascii_filenames(self):
        """core.quotepath defaults to true, which C-quotes non-ASCII names in
        plain `git ls-files` output ("caf\\303\\251.yaml" as literal text) --
        a path that does not exist on disk. -z must be used to avoid that."""
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"café.yaml": "a: 1\n", "app.py": "x = 1\n"})
            git_init(root)
            git_commit_all(root)
            files, method = walk_repo(root)
            self.assertEqual(method, "git")
            self.assertEqual(files, ["app.py", "café.yaml"])
            self.assertEqual(read_text(root, "café.yaml"), "a: 1\n")

    def test_non_ascii_filename_is_still_classifiable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"café.env": "A=1\n"})
            git_init(root)
            git_commit_all(root)
            files, _ = walk_repo(root)
            self.assertEqual(classify_files(root, files)["env"], ["café.env"])

    def test_git_listing_preserves_filenames_with_spaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"my file.py": "x = 1\n"})
            git_init(root)
            git_commit_all(root)
            files, method = walk_repo(root)
            self.assertEqual(method, "git")
            self.assertEqual(files, ["my file.py"])

    def test_split_git_z_survives_non_utf8_bytes(self):
        """A git-tracked filename that is not valid UTF-8 is impossible to
        create on this machine's APFS, so this cannot be exercised through a
        real git repo here -- it would need an ext4/Linux filesystem. This
        instead calls the decoding step directly with crafted invalid-UTF-8
        bytes, proving two things unconditionally on any OS: the decode does
        not raise UnicodeDecodeError, and surrogateescape round-trips the
        exact original bytes losslessly. It does not prove git itself always
        emits such bytes the same way -- only that this function tolerates
        them if it does."""
        raw = b"a.py\x00b\xff\xfe.py\x00"
        names = _split_git_z(raw)
        self.assertEqual(names, ["a.py", "b\udcff\udcfe.py"])
        self.assertEqual(names[1].encode("utf-8", "surrogateescape"), b"b\xff\xfe.py")

    def test_split_git_z_drops_trailing_empty_string(self):
        self.assertEqual(_split_git_z(b"a.py\x00b.py\x00"), ["a.py", "b.py"])
        self.assertEqual(_split_git_z(b""), [])


if __name__ == "__main__":
    unittest.main()

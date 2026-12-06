import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import profile_inventory
from repobuilder import build_repo, git_commit_all, git_init
from stderr_json import last_error


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = profile_inventory.main(argv)
    return code, out.getvalue(), err.getvalue()


class TestCli(unittest.TestCase):
    def test_emits_json_and_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"go.mod": "module x\n", "main.go": "package main\n"})
            code, out, _ = run([str(root)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["languages"][0]["name"], "go")

    def test_json_flag_is_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"go.mod": "module x\n"})
            code, out, _ = run([str(root), "--json"])
        self.assertEqual(code, 0)
        self.assertIn("coverage_confidence", json.loads(out))

    def test_output_is_deterministic_with_sorted_keys(self):
        """The determinism contract: sorted keys, byte-stable across runs."""
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"go.mod": "module x\n"})
            _, first, _ = run([str(root)])
            _, second, _ = run([str(root)])
        self.assertEqual(first, second)
        self.assertEqual(first, json.dumps(json.loads(first), indent=2, sort_keys=True) + "\n")

    def test_indent_flag_changes_formatting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"go.mod": "module x\n"})
            _, compact, _ = run([str(root), "--indent", "0"])
            _, pretty, _ = run([str(root), "--indent", "4"])
        self.assertLess(len(compact.splitlines()), len(pretty.splitlines()))

    def test_missing_path_exits_two_with_json_error(self):
        code, out, err = run(["/nonexistent/path/xyz"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        last_error(err, only=True)

    def test_file_instead_of_directory_exits_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"a.py": "x = 1\n"})
            code, _, _ = run([str(root / "a.py")])
        self.assertEqual(code, 2)

    def test_failure_is_one_json_error_object(self):
        code, _, err = run(["/nonexistent/path/xyz"])
        lines = err.strip().splitlines()
        self.assertEqual(code, 2)
        self.assertEqual(len(lines), 1)
        self.assertEqual(list(json.loads(lines[0])), ["error"])

    def test_usage_error_is_one_json_error_object(self):
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as exc:
            profile_inventory.main(["--no-such-flag"])
        self.assertEqual(exc.exception.code, 2)
        self.assertTrue(json.loads(err.getvalue())["error"].startswith("usage: "))


def test_a_missing_path_error_names_the_path(tmp_path):
    code, _, err = run([str(tmp_path / "nope")])
    assert code == 2
    assert "nope" in json.loads(err)["error"] and "None" not in json.loads(err)["error"]


def test_profile_inventory_defaults_to_the_top_level(tmp_path, monkeypatch):
    root = git_init(
        build_repo(tmp_path / "repo", {"go.mod": "module x\n", "main.go": "package main\n", "sub/readme.txt": "x\n"})
    )
    git_commit_all(root)
    monkeypatch.chdir(root / "sub")
    code, out, _ = run([])
    assert code == 0
    assert json.loads(out)["languages"][0]["name"] == "go"  # the top level, not the subdirectory


def test_profile_inventory_without_git_defaults_to_the_current_directory(tmp_path, monkeypatch):
    root = build_repo(tmp_path / "plain", {"go.mod": "module x\n", "main.go": "package main\n"})
    monkeypatch.chdir(root)
    code, out, _ = run([])
    assert code == 0 and json.loads(out)["languages"][0]["name"] == "go"


if __name__ == "__main__":
    unittest.main()

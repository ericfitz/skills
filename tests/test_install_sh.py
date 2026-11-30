# tests/test_install_sh.py
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[1]
INSTALL_SH = REPO / "scripts" / "install.sh"


class TestInstallSh(unittest.TestCase):
    def test_exists(self):
        self.assertTrue(INSTALL_SH.is_file(), f"{INSTALL_SH} does not exist")

    def test_executable(self):
        mode = INSTALL_SH.stat().st_mode
        self.assertTrue(mode & stat.S_IXUSR, f"{INSTALL_SH} is not executable")

    def test_syntax(self):
        result = subprocess.run(
            ["bash", "-n", str(INSTALL_SH)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"bash -n failed:\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )

    def test_no_git_add_all_footgun(self):
        text = INSTALL_SH.read_text(encoding="utf-8")
        self.assertNotIn("git add -A", text)
        self.assertNotIn("git add .", text)


STALE = (
    'bash -c \'p=$(ls -d "$HOME"/.codex/plugins/cache/estack/github/*/scripts/refresh_gh_projects.py '
    '2>/dev/null | sort -V | tail -1); [ -n "$p" ] && exec python3 "$p"; exit 0\''
)
CURRENT = STALE.replace("estack/github/", "estack/issues/")
OLDEST = STALE.replace("cache/estack/", "cache/efitz-skills/")

CODEX_STUB = """#!/usr/bin/env bash
case "$*" in
  "plugin marketplace list --json") echo '{"marketplaces": [{"name": "estack"}]}' ;;
  "plugin list --json") echo '{"installed": []}' ;;
esac
exit 0
"""


def group(*commands, matcher="startup"):
    return {"matcher": matcher, "hooks": [{"type": "command", "command": c, "shell": "bash"} for c in commands]}


def hooks_doc(*groups):
    return {"hooks": {"SessionStart": list(groups)}}


class InstallerCase(unittest.TestCase):
    """Runs the installer against a temp HOME with a stub codex on PATH (never the real ~/.codex)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.home = root / "home"
        self.codex_dir = self.home / ".codex"
        self.codex_dir.mkdir(parents=True)
        self.hooks = self.codex_dir / "hooks.json"
        self.backup = self.codex_dir / "hooks.json.bak"
        stub_dir = root / "bin"
        stub_dir.mkdir()
        stub = stub_dir / "codex"
        stub.write_text(CODEX_STUB)
        stub.chmod(0o755)
        self.env = {**os.environ, "HOME": str(self.home), "PATH": f"{stub_dir}{os.pathsep}{os.environ['PATH']}"}

    def tearDown(self):
        self._tmp.cleanup()

    def run_installer(self, *args, expect=0):
        result = subprocess.run(
            ["bash", str(INSTALL_SH), *(args or ("codex",))],
            capture_output=True,
            text=True,
            env=self.env,
        )
        self.assertEqual(result.returncode, expect, f"stdout: {result.stdout}\nstderr: {result.stderr}")
        return result

    def write_hooks(self, doc):
        self.hooks.write_text(json.dumps(doc))

    def session_start(self):
        return json.loads(self.hooks.read_text())["hooks"]["SessionStart"]


class TestLegacyHookCleanup(InstallerCase):
    def test_removes_the_current_legacy_command_and_backs_up(self):
        self.write_hooks(hooks_doc(group(CURRENT)))
        original = self.hooks.read_text()
        result = self.run_installer()
        self.assertEqual(self.session_start(), [])
        self.assertEqual(self.backup.read_text(), original)
        self.assertIn("removed 1 legacy", result.stdout)

    def test_removes_the_stale_github_form(self):
        self.write_hooks(hooks_doc(group(STALE)))
        self.run_installer()
        self.assertEqual(self.session_start(), [])

    def test_removes_the_efitz_skills_form(self):
        self.write_hooks(hooks_doc(group(OLDEST)))
        result = self.run_installer()
        self.assertEqual(self.session_start(), [])
        self.assertNotIn("non-estack", result.stderr)

    def test_removes_more_than_one_entry(self):
        self.write_hooks(hooks_doc(group(STALE, CURRENT), group(OLDEST)))
        result = self.run_installer()
        self.assertEqual(self.session_start(), [])
        self.assertIn("removed 3 legacy", result.stdout)

    def test_wrong_shapes_are_left_untouched_with_a_warning(self):
        for doc in ({"hooks": []}, {"hooks": {"SessionStart": {}}}):
            with self.subTest(doc=doc):
                self.write_hooks(doc)
                before = self.hooks.read_bytes()
                result = self.run_installer()
                self.assertEqual(self.hooks.read_bytes(), before)
                self.assertFalse(self.backup.exists())
                self.assertIn("warning", result.stderr)

    def test_unwritable_directory_warns_and_still_succeeds(self):
        self.write_hooks(hooks_doc(group(CURRENT)))
        before = self.hooks.read_bytes()
        self.codex_dir.chmod(0o555)
        try:
            if os.access(self.codex_dir, os.W_OK):
                self.skipTest("directory permissions are not enforced")
            result = self.run_installer()
        finally:
            self.codex_dir.chmod(0o755)
        self.assertEqual(self.hooks.read_bytes(), before)
        self.assertIn("could not update", result.stderr)
        self.assertIn("Review hooks", result.stdout)

    def leftovers(self):
        return sorted(p.name for p in self.codex_dir.iterdir() if ".tmp" in p.name)

    def test_symlinked_hooks_json_keeps_the_link_and_cleans_the_target(self):
        real = self.home / "dotfiles" / "hooks.json"
        real.parent.mkdir()
        real.write_text(json.dumps(hooks_doc(group(CURRENT))))
        original = real.read_text()
        self.hooks.symlink_to(real)
        self.run_installer()
        self.assertTrue(self.hooks.is_symlink())
        self.assertEqual(json.loads(real.read_text())["hooks"]["SessionStart"], [])
        self.assertEqual(self.backup.read_text(), original)
        self.assertFalse(self.backup.is_symlink())

    def test_failed_write_with_existing_backup_warns_and_leaves_no_temp_file(self):
        self.write_hooks(hooks_doc(group(CURRENT)))
        self.backup.write_text("original")
        before = self.hooks.read_bytes()
        self.codex_dir.chmod(0o555)
        try:
            if os.access(self.codex_dir, os.W_OK):
                self.skipTest("directory permissions are not enforced")
            result = self.run_installer()
        finally:
            self.codex_dir.chmod(0o755)
        self.assertEqual(self.hooks.read_bytes(), before)
        self.assertEqual(self.backup.read_text(), "original")
        self.assertIn("could not update", result.stderr)
        self.assertEqual(self.leftovers(), [])

    def test_failed_backup_leaves_no_bak_or_temp_file(self):
        self.write_hooks(hooks_doc(group(CURRENT)))
        self.codex_dir.chmod(0o555)
        try:
            if os.access(self.codex_dir, os.W_OK):
                self.skipTest("directory permissions are not enforced")
            self.run_installer()
        finally:
            self.codex_dir.chmod(0o755)
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.leftovers(), [])

    def test_rewritten_file_keeps_the_original_mode(self):
        self.write_hooks(hooks_doc(group(CURRENT)))
        self.hooks.chmod(0o640)
        self.run_installer()
        self.assertEqual(self.hooks.stat().st_mode & 0o777, 0o640)

    def test_no_notice_when_a_removed_handler_is_last_in_its_group(self):
        self.write_hooks(hooks_doc(group("a", CURRENT), group("b")))
        result = self.run_installer()
        self.assertNotIn("notice:", result.stdout)

    def test_odd_shapes_are_kept_and_do_not_crash(self):
        odd = [
            "not-a-group",
            {"matcher": "x", "hooks": "nope"},
            {"matcher": "y", "hooks": ["a-string-handler", {"type": "command", "command": 5}, {"type": "command"}]},
        ]
        self.write_hooks(hooks_doc(group(CURRENT), *odd))
        self.run_installer()
        self.assertEqual(self.session_start(), odd)

    def test_no_notice_when_only_trailing_entries_are_removed(self):
        for doc in (
            hooks_doc(group(CURRENT, STALE)),
            hooks_doc(group("agentbus identity"), group(CURRENT, STALE)),
            hooks_doc(group("agentbus identity", CURRENT, STALE)),
        ):
            with self.subTest(doc=doc):
                self.backup.unlink(missing_ok=True)
                self.write_hooks(doc)
                result = self.run_installer()
                self.assertNotIn("notice:", result.stdout)

    def test_notice_when_a_legacy_handler_precedes_another_in_a_group(self):
        self.write_hooks(hooks_doc(group(CURRENT, "agentbus identity")))
        result = self.run_installer()
        self.assertIn("notice:", result.stdout)

    def test_shared_group_keeps_other_handlers(self):
        self.write_hooks(hooks_doc(group("agentbus identity", CURRENT)))
        self.run_installer()
        (remaining,) = self.session_start()
        self.assertEqual([h["command"] for h in remaining["hooks"]], ["agentbus identity"])

    def test_unrelated_hooks_are_untouched(self):
        other = group("agentbus identity")
        doc = hooks_doc(other, group(CURRENT))
        doc["hooks"]["Stop"] = [other]
        self.write_hooks(doc)
        self.run_installer()
        data = json.loads(self.hooks.read_text())
        self.assertEqual(data["hooks"]["SessionStart"], [other])
        self.assertEqual(data["hooks"]["Stop"], [other])

    def test_non_estack_refresh_handler_is_kept_with_a_warning(self):
        command = "python3 /opt/mine/refresh_gh_projects.py"
        self.write_hooks(hooks_doc(group(command)))
        before = self.hooks.read_bytes()
        result = self.run_installer()
        self.assertEqual(self.hooks.read_bytes(), before)
        self.assertFalse(self.backup.exists())
        self.assertIn("non-estack refresh_gh_projects.py", result.stderr)

    def test_missing_file_is_a_noop(self):
        self.run_installer()
        self.assertFalse(self.hooks.exists())
        self.assertFalse(self.backup.exists())

    def test_malformed_json_is_left_byte_identical_with_a_warning(self):
        self.hooks.write_bytes(b'{"hooks": [oops')
        result = self.run_installer()
        self.assertEqual(self.hooks.read_bytes(), b'{"hooks": [oops')
        self.assertFalse(self.backup.exists())
        self.assertIn("warning", result.stderr)

    def test_non_object_json_is_left_byte_identical_with_a_warning(self):
        self.hooks.write_bytes(b'["a", "b"]')
        result = self.run_installer()
        self.assertEqual(self.hooks.read_bytes(), b'["a", "b"]')
        self.assertFalse(self.backup.exists())
        self.assertIn("expected an object", result.stderr)

    def test_backup_only_on_change(self):
        self.write_hooks(hooks_doc(group("agentbus identity")))
        self.run_installer()
        self.assertFalse(self.backup.exists())

    def test_existing_backup_is_never_overwritten(self):
        self.backup.write_text("original")
        self.write_hooks(hooks_doc(group(CURRENT)))
        result = self.run_installer()
        self.assertEqual(self.backup.read_text(), "original")
        self.assertEqual(self.session_start(), [])
        self.assertIn("already exists", result.stdout)

    def test_second_run_writes_nothing(self):
        self.write_hooks(hooks_doc(group(CURRENT)))
        self.run_installer()
        after_first = self.hooks.read_bytes()
        mtime = self.hooks.stat().st_mtime_ns
        self.run_installer()
        self.assertEqual(self.hooks.read_bytes(), after_first)
        self.assertEqual(self.hooks.stat().st_mtime_ns, mtime)

    def test_dropping_a_group_that_is_not_last_prints_a_notice(self):
        self.write_hooks(hooks_doc(group(CURRENT), group("agentbus identity")))
        result = self.run_installer()
        self.assertIn("notice:", result.stdout)

    def test_dropping_the_last_group_prints_no_notice(self):
        self.write_hooks(hooks_doc(group("agentbus identity"), group(CURRENT)))
        result = self.run_installer()
        self.assertNotIn("notice:", result.stdout)

    def test_prints_the_trust_note(self):
        result = self.run_installer()
        self.assertIn("Review hooks", result.stdout)
        self.assertIn("--harness codex hooks", result.stdout)
        self.assertNotIn("optional under Codex", result.stdout)


class TestTargets(InstallerCase):
    def test_claude_target_leaves_hooks_json_untouched(self):
        self.write_hooks(hooks_doc(group(CURRENT)))
        before = self.hooks.read_bytes()
        self.run_installer("claude")
        self.assertEqual(self.hooks.read_bytes(), before)

    def test_all_target_runs_the_cleanup(self):
        self.write_hooks(hooks_doc(group(CURRENT)))
        self.run_installer("all")
        self.assertEqual(self.session_start(), [])

    def test_rejects_a_second_target(self):
        self.write_hooks(hooks_doc(group(CURRENT)))
        before = self.hooks.read_bytes()
        result = self.run_installer("codex", "claude", expect=1)
        self.assertIn("Only one of", result.stderr)
        self.assertEqual(self.hooks.read_bytes(), before)

    def test_rejects_an_unknown_argument(self):
        result = self.run_installer("--frob", expect=1)
        self.assertIn("Unknown argument", result.stderr)


class TestRetiredArguments(InstallerCase):
    def test_retired_arguments_fail_with_the_message(self):
        for args in (("codex-hook",), ("codex", "--codex-session-hook"), ("--codex-session-hook",)):
            with self.subTest(args=args):
                self.write_hooks(hooks_doc(group(CURRENT)))
                before = self.hooks.read_bytes()
                result = self.run_installer(*args, expect=1)
                self.assertIn("retired", result.stderr)
                self.assertIn("#122", result.stderr)
                self.assertEqual(self.hooks.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()

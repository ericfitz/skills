import contextlib
import io
import unittest
from pathlib import Path
from unittest import mock

from bumplib.trackers import github as tr

BASE = Path(__file__).resolve().parents[1]
FIX = BASE / "tests" / "fixtures" / "bump"


class TestGitHubTracker(unittest.TestCase):
    def test_parse_issues(self):
        ctx = tr.parse_issues((FIX / "dep_issues.json").read_text())
        self.assertEqual(ctx.issues[0]["id"], "#7")
        self.assertIn("dependencies", ctx.issues[0]["labels"])

    def test_handle_missing_gh(self):
        """Regression test: missing gh binary returns empty Context."""
        with mock.patch("bumplib.trackers.github.shutil.which", return_value=None):
            ctx = tr.handle("issues", [])
            self.assertEqual(ctx.issues, [])
            self.assertEqual(ctx.pullRequests, [])

    def test_a_missing_gh_warns(self):
        err = io.StringIO()
        with mock.patch("bumplib.trackers.github.shutil.which", return_value=None), contextlib.redirect_stderr(err):
            tr.handle("issues", [])
        self.assertIn("warning: gh not found; issues skipped", err.getvalue())

    def test_a_failed_issue_list_is_an_error(self):
        done = mock.Mock(returncode=1, stdout="", stderr="gh: HTTP 502")
        with (
            mock.patch("bumplib.trackers.github.shutil.which", return_value="/usr/bin/gh"),
            mock.patch("bumplib.trackers.github._run", return_value=done),
            self.assertRaises(RuntimeError) as cm,
        ):
            tr.handle("issues", [])
        self.assertIn("gh issue list failed (exit 1)", str(cm.exception))
        self.assertIn("HTTP 502", str(cm.exception))

    def _ok(self, stdout):
        done = mock.Mock(returncode=0, stdout=stdout, stderr="")
        with (
            mock.patch("bumplib.trackers.github.shutil.which", return_value="/usr/bin/gh"),
            mock.patch("bumplib.trackers.github._run", return_value=done),
        ):
            return tr.handle("issues", [])

    def test_exit_zero_with_empty_stdout_is_an_error(self):
        for text in ("", " \n"):
            with self.subTest(text=text), self.assertRaises(RuntimeError) as cm:
                self._ok(text)
            self.assertIn("printed nothing (exit 0)", str(cm.exception))
        self.assertEqual(self._ok("[]").issues, [])

    def test_a_non_list_document_is_a_named_error(self):
        for text in ('"x"', '{"message": "boom"}', "3", "[3]"):
            with self.subTest(text=text), self.assertRaises(ValueError) as cm:
                tr.parse_issues(text)
            self.assertIn("gh issue list output", str(cm.exception))


if __name__ == "__main__":
    unittest.main()

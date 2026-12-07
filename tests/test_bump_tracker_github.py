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


if __name__ == "__main__":
    unittest.main()

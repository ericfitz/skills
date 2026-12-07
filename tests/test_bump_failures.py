import contextlib
import io
import subprocess
import unittest

from bumplib import failures


def _done(stdout="", stderr=""):
    return subprocess.CompletedProcess([], 1, stdout, stderr)


class TestErrorTail(unittest.TestCase):
    def test_keeps_the_last_300_characters_of_stderr(self):
        self.assertEqual(failures.error_tail(_done("OUT", "ERR" + "e" * 400)), "e" * 300)

    def test_falls_back_to_stdout_only_when_asked(self):
        r = _done("  out text  ", "  \n")
        self.assertEqual(failures.error_tail(r), "out text")
        self.assertEqual(failures.error_tail(r, stdout_fallback=True), "out text")
        self.assertEqual(failures.error_tail(r, stdout_fallback=False), "")

    def test_stderr_wins_over_stdout_without_the_fallback(self):
        self.assertEqual(failures.error_tail(_done("out", "err"), stdout_fallback=False), "err")

    def test_masks_a_url_credential_and_a_token_query(self):
        tail = failures.error_tail(_done("", "Get https://user:pw@host/x?a=1&token=abc123: 401"))
        self.assertIn("://***@host/x", tail)
        self.assertIn("token=***", tail)
        self.assertNotIn("pw@", tail)
        self.assertNotIn("abc123", tail)

    def test_masks_every_query_credential_name(self):
        for name in ("token", "access_token", "key", "password", "secret"):
            with self.subTest(name=name):
                tail = failures.error_tail(_done("", f"Get https://host/x?a=1&{name}=hunter2: 401"))
                self.assertIn(f"{name}=***", tail)
                self.assertNotIn("hunter2", tail)


class TestMask(unittest.TestCase):
    def test_masks_a_credential_url_and_a_token_query(self):
        out = failures.mask("GET https://user:hunter2@host/?token=abc failed")
        self.assertNotIn("hunter2", out)
        self.assertNotIn("abc", out)
        self.assertIn("://***@host", out)
        self.assertIn("token=***", out)

    def test_leaves_plain_text_alone(self):
        self.assertEqual(failures.mask("ENOLOCK: no lockfile"), "ENOLOCK: no lockfile")


class TestExitNote(unittest.TestCase):
    def test_with_a_tail(self):
        self.assertEqual(failures.exit_note(_done("", "boom")), "(exit 1): boom")

    def test_empty_tail_has_no_dangling_colon(self):
        self.assertEqual(failures.exit_note(_done("", "")), "(exit 1)")

    def test_explicit_tail_overrides(self):
        self.assertEqual(failures.exit_note(_done("o", "e"), tail=""), "(exit 1)")


class TestWarn(unittest.TestCase):
    def test_writes_exactly_one_warning_line_to_stderr(self):
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            failures.warn("x")
        self.assertEqual(err.getvalue(), "warning: x\n")
        self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()

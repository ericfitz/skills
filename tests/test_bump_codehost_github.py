import contextlib
import io
import json
import unittest
from pathlib import Path
from unittest import mock

from bumplib.codehosts import github as gh

BASE = Path(__file__).resolve().parents[1]
FIX = BASE / "tests" / "fixtures" / "bump"


class TestGitHubCodeHost(unittest.TestCase):
    def test_parse_alerts(self):
        advs = gh.parse_alerts((FIX / "dependabot_alerts.json").read_text())
        self.assertEqual(advs[0].package, "qs")
        self.assertEqual(advs[0].severity, "HIGH")
        self.assertEqual(advs[0].fixed, "6.14.2")

    def test_parse_alerts_null_first_patched_version(self):
        """Regression: an alert with first_patched_version=null (no fix
        released yet, e.g. nltk GHSA-p4gq-832x-fm9v) must parse, not crash,
        and yield an empty `fixed`."""
        advs = gh.parse_alerts((FIX / "dependabot_alerts.json").read_text())
        nltk = next(a for a in advs if a.package == "nltk")
        self.assertEqual(nltk.fixed, "")
        self.assertEqual(nltk.severity, "HIGH")

    def test_parse_alerts_normalizes_ecosystem_to_the_contract_names(self):
        advs = {a.package: a for a in gh.parse_alerts((FIX / "dependabot_alerts.json").read_text())}
        self.assertEqual(advs["qs"].ecosystem, "node")
        self.assertEqual(advs["nltk"].ecosystem, "python")
        self.assertEqual(advs["pypdf"].ecosystem, "python")

    def test_parse_alerts_passes_an_unmapped_ecosystem_through_lowercased(self):
        advs = {a.package: a for a in gh.parse_alerts((FIX / "dependabot_alerts.json").read_text())}
        self.assertEqual(advs["rack"].ecosystem, "rubygems")

    def test_parse_alerts_carries_ghsa_and_cve_ids(self):
        advs = {a.package: a for a in gh.parse_alerts((FIX / "dependabot_alerts.json").read_text())}
        self.assertEqual(advs["pypdf"].ids, ["GHSA-v247-6f48-mgcj", "CVE-2026-102999"])
        self.assertEqual(advs["qs"].ids, [])

    def test_parse_alerts_records_the_manifest_as_location(self):
        advs = {a.package: a for a in gh.parse_alerts((FIX / "dependabot_alerts.json").read_text())}
        self.assertEqual(advs["pypdf"].location, "writing/skills/boring/uv.lock")
        self.assertEqual(advs["qs"].location, "")

    def test_alerts_asks_for_every_open_alert(self):
        text = (FIX / "dependabot_alerts.json").read_text()
        done = mock.Mock(returncode=0, stdout=text, stderr="")
        with (
            mock.patch("bumplib.codehosts.github.shutil.which", return_value="/usr/bin/gh"),
            mock.patch("bumplib.codehosts.github._run", return_value=done) as run,
        ):
            result = gh.handle("alerts", [])
        run.assert_called_once_with(
            ["gh", "api", "--paginate", "repos/{owner}/{repo}/dependabot/alerts?state=open&per_page=100"]
        )
        self.assertEqual(len(result), len(gh.parse_alerts(text)))

    def test_parse_alerts_accepts_one_array_per_page(self):
        text = (FIX / "dependabot_alerts.json").read_text()
        one = gh.parse_alerts(text)
        two = gh.parse_alerts(text + "\n" + text)
        self.assertEqual(len(two), 2 * len(one))
        self.assertEqual([a.package for a in two], [a.package for a in one] * 2)

    def test_parse_alerts_still_skips_an_alert_that_is_not_open(self):
        alerts = json.loads((FIX / "dependabot_alerts.json").read_text())
        closed = json.loads(json.dumps(alerts[0]))
        closed["state"] = "fixed"
        closed["dependency"]["package"]["name"] = "closed-pkg"
        advs = gh.parse_alerts(json.dumps([*alerts, closed]))
        self.assertNotIn("closed-pkg", [a.package for a in advs])
        self.assertEqual(len(advs), len(gh.parse_alerts(json.dumps(alerts))))

    def test_parse_alerts_rejects_an_error_object(self):
        with self.assertRaisesRegex(ValueError, "dict, not a list"):
            gh.parse_alerts('{"message": "Not Found"}')

    def test_parse_alerts_rejects_an_error_object_after_a_page(self):
        with self.assertRaisesRegex(ValueError, "dict, not a list"):
            gh.parse_alerts('[]\n{"message": "x"}')

    def test_parse_alerts_rejects_a_non_object_element(self):
        with self.assertRaisesRegex(ValueError, "str, not an object"):
            gh.parse_alerts('["oops"]')

    def test_parse_alerts_rejects_an_alert_without_a_package_name(self):
        alert = json.loads((FIX / "dependabot_alerts.json").read_text())[0]
        for label, mutate in (
            ("no dependency", lambda d: d.pop("dependency")),
            ("dependency not an object", lambda d: d.__setitem__("dependency", "x")),
            ("no package", lambda d: d["dependency"].pop("package")),
            ("no name", lambda d: d["dependency"]["package"].pop("name")),
            ("empty name", lambda d: d["dependency"]["package"].__setitem__("name", "")),
            ("name not a string", lambda d: d["dependency"]["package"].__setitem__("name", 5)),
        ):
            bad = json.loads(json.dumps(alert))
            mutate(bad)
            with self.subTest(label), self.assertRaisesRegex(ValueError, "no package name"):
                gh.parse_alerts(json.dumps([bad]))
        with self.assertRaisesRegex(ValueError, "no package name"):
            gh.parse_alerts('[{"state": "open"}]')

    def test_parse_alerts_rejects_malformed_text_after_a_page(self):
        with self.assertRaises(ValueError):
            gh.parse_alerts("[]\nnot json")

    def test_parse_prs(self):
        ctx = gh.parse_prs((FIX / "dep_prs.json").read_text())
        self.assertEqual(ctx.pullRequests[0]["id"], "#42")

    def test_merge_cmd(self):
        self.assertEqual(gh.merge_cmd(42), ["gh", "pr", "merge", "42", "--squash", "--delete-branch"])

    def test_open_pr_cmd_passes_title_as_arg(self):
        # title with shell metacharacters must appear as its own list element, unescaped
        cmd = gh.open_pr_cmd("bump-x", "main", "bump; rm -rf /", "body")
        self.assertIn("bump; rm -rf /", cmd)
        self.assertEqual(cmd[0:2], ["gh", "pr"])

    def _failed_alerts(self, fixture, stderr):
        done = mock.Mock(returncode=1, stdout=(FIX / fixture).read_text(), stderr=stderr)
        with (
            mock.patch("bumplib.codehosts.github.shutil.which", return_value="/usr/bin/gh"),
            mock.patch("bumplib.codehosts.github._run", return_value=done),
        ):
            return gh.handle("alerts", [])

    def test_a_403_is_an_error(self):
        err = "gh: You are not authorized to perform this operation. (HTTP 403)"
        with self.assertRaises(RuntimeError) as cm:
            self._failed_alerts("gh_alerts_fail_403.json", err)
        self.assertIn("gh api dependabot alerts failed (exit 1)", str(cm.exception))
        self.assertIn("HTTP 403", str(cm.exception))

    def test_a_404_is_an_error(self):
        with self.assertRaises(RuntimeError) as cm:
            self._failed_alerts("gh_alerts_fail_404.json", "gh: Not Found (HTTP 404)")
        self.assertIn("gh api dependabot alerts failed (exit 1)", str(cm.exception))
        self.assertIn("HTTP 404", str(cm.exception))

    def test_a_failure_after_earlier_pages_is_an_error(self):
        page = (FIX / "dependabot_alerts.json").read_text()
        done = mock.Mock(returncode=1, stdout=page, stderr="gh: HTTP 502")
        with (
            mock.patch("bumplib.codehosts.github.shutil.which", return_value="/usr/bin/gh"),
            mock.patch("bumplib.codehosts.github._run", return_value=done),
            self.assertRaises(RuntimeError),
        ):
            gh.handle("alerts", [])

    def test_a_failure_with_empty_stderr_is_still_an_error(self):
        with self.assertRaises(RuntimeError):
            self._failed_alerts("gh_alerts_fail_404.json", "")

    def test_alerts_missing_gh_binary(self):
        """Regression test: alerts verb should return [] when gh is missing."""
        with mock.patch("bumplib.codehosts.github.shutil.which", return_value=None):
            result = gh.handle("alerts", [])
            self.assertEqual(result, [])

    def _warned(self, verb):
        err = io.StringIO()
        with mock.patch("bumplib.codehosts.github.shutil.which", return_value=None), contextlib.redirect_stderr(err):
            gh.handle(verb, [])
        return err.getvalue()

    def test_a_missing_gh_warns_for_alerts_and_prs(self):
        self.assertIn("warning: gh not found; alerts skipped", self._warned("alerts"))
        self.assertIn("warning: gh not found; prs skipped", self._warned("prs"))

    def test_a_failed_pr_list_is_an_error(self):
        done = mock.Mock(returncode=1, stdout="", stderr="gh: HTTP 502")
        with (
            mock.patch("bumplib.codehosts.github.shutil.which", return_value="/usr/bin/gh"),
            mock.patch("bumplib.codehosts.github._run", return_value=done),
            self.assertRaises(RuntimeError) as cm,
        ):
            gh.handle("prs", [])
        self.assertIn("gh pr list failed (exit 1)", str(cm.exception))
        self.assertIn("HTTP 502", str(cm.exception))

    def _ok(self, verb, stdout):
        done = mock.Mock(returncode=0, stdout=stdout, stderr="")
        with (
            mock.patch("bumplib.codehosts.github.shutil.which", return_value="/usr/bin/gh"),
            mock.patch("bumplib.codehosts.github._run", return_value=done),
        ):
            return gh.handle(verb, [])

    def test_exit_zero_with_empty_stdout_is_an_error(self):
        for verb in ("alerts", "prs"):
            for text in ("", "  \n"):
                with self.subTest(verb=verb, text=text), self.assertRaises(RuntimeError) as cm:
                    self._ok(verb, text)
                self.assertIn("printed nothing (exit 0)", str(cm.exception))

    def test_an_empty_list_is_still_none(self):
        self.assertEqual(self._ok("alerts", "[]"), [])
        self.assertEqual(self._ok("prs", "[]").pullRequests, [])

    def test_a_non_list_pr_document_is_a_named_error(self):
        for text in ('"x"', '{"message": "boom"}', "3"):
            with self.subTest(text=text), self.assertRaises(ValueError) as cm:
                gh.parse_prs(text)
            self.assertIn("gh pr list output", str(cm.exception))
        with self.assertRaises(ValueError):
            gh.parse_prs("[3]")

    def test_prs_missing_gh_binary(self):
        """Regression test: prs verb should return empty Context when gh is missing."""
        with mock.patch("bumplib.codehosts.github.shutil.which", return_value=None):
            result = gh.handle("prs", [])
            # Should be an empty Context
            self.assertEqual(result.issues, [])
            self.assertEqual(result.pullRequests, [])


class TestOpenPrSurfacesStderr(unittest.TestCase):
    """#36: `gh pr create` writes its failure reason to stderr and only the PR URL to
    stdout, so an adapter that returns stdout alone reports every failure as "".
    The skill scrapes the URL out of `output` on success, so stderr must be appended
    only on the failure path (gh may warn on stderr even when it succeeds)."""

    def _handle(self, rc, stdout, stderr):
        with (
            mock.patch("bumplib.codehosts.github.shutil.which", return_value="/usr/bin/gh"),
            mock.patch(
                "bumplib.codehosts.github._run", return_value=mock.Mock(returncode=rc, stdout=stdout, stderr=stderr)
            ),
        ):
            return gh.handle("open-pr", ["bump-x", "main", "title", "body"])

    def test_failure_includes_stderr(self):
        err = 'a pull request for branch "bump-x" into branch "main" already exists:\nhttps://github.com/o/r/pull/856\n'
        result = self._handle(1, "", err)
        self.assertFalse(result["ok"])
        self.assertIn("already exists", result["output"])
        self.assertIn("pull/856", result["output"])

    def test_failure_keeps_stdout_too(self):
        result = self._handle(1, "partial\n", "HTTP 503\n")
        self.assertEqual(result["output"], "partial\nHTTP 503")

    def test_success_output_is_stdout_only(self):
        result = self._handle(0, "https://github.com/o/r/pull/857\n", "Warning: 1 uncommitted change\n")
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "https://github.com/o/r/pull/857")


class TestOpenPrBase(unittest.TestCase):
    """#86: the PR base must be the caller-supplied default branch, never a literal."""

    def test_base_is_supplied_value(self):
        cmd = gh.open_pr_cmd("bump-x", "develop", "t", "b")
        self.assertEqual(cmd[cmd.index("--base") + 1], "develop")
        self.assertNotIn("main", cmd)

    def test_base_is_required(self):
        with self.assertRaises(TypeError):
            gh.open_pr_cmd("bump-x", "t", "b")  # the old 3-arg form

    def test_empty_base_rejected(self):
        with self.assertRaises(ValueError):
            gh.open_pr_cmd("bump-x", "", "t", "b")

    def test_open_pr_verb_passes_base(self):
        with (
            mock.patch("bumplib.codehosts.github.shutil.which", return_value="/usr/bin/gh"),
            mock.patch(
                "bumplib.codehosts.github._run", return_value=mock.Mock(returncode=0, stdout="u\n", stderr="")
            ) as run,
        ):
            gh.handle("open-pr", ["bump-x", "trunk", "t", "b"])
        argv = run.call_args[0][0]
        self.assertEqual(argv[argv.index("--base") + 1], "trunk")

    def test_default_branch_open_pr_and_pr_status_mask_a_url_credential(self):
        leak = mock.Mock(returncode=1, stdout="", stderr="fatal: https://user:pw@git.example/r.git denied")
        with (
            mock.patch("bumplib.codehosts.github.shutil.which", return_value="/usr/bin/gh"),
            mock.patch("bumplib.codehosts.github._run", return_value=leak),
        ):
            outs = [
                gh.handle("default-branch", [])["output"],
                gh.handle("open-pr", ["b", "main", "t", "b"])["output"],
                gh.handle("pr-status", ["7"])["error"],
                gh.handle("merge-pr", ["7"])["output"],
            ]
        for text in outs:
            self.assertIn("://***@git.example", text)
            self.assertNotIn("pw@", text)

    def test_open_pr_verb_without_base_is_error(self):
        with (
            mock.patch("bumplib.codehosts.github.shutil.which", return_value="/usr/bin/gh"),
            mock.patch("bumplib.codehosts.github._run") as run,
        ):
            result = gh.handle("open-pr", ["bump-x", "t", "b"])
        self.assertFalse(result["ok"])
        run.assert_not_called()


class TestDefaultBranch(unittest.TestCase):
    """#86: resolve origin/HEAD first, then gh; never silently default to main."""

    @staticmethod
    def _run_factory(responses):
        def fake(args):
            key = args[0] if args[0] == "git" else "gh"
            rc, out, err = responses[key]
            return mock.Mock(returncode=rc, stdout=out, stderr=err)

        return fake

    def _handle(self, responses, gh_present=True):
        with (
            mock.patch("bumplib.codehosts.github.shutil.which", return_value="/usr/bin/gh" if gh_present else None),
            mock.patch("bumplib.codehosts.github._run", self._run_factory(responses)),
        ):
            return gh.handle("default-branch", [])

    def test_origin_head(self):
        r = self._handle({"git": (0, "origin/develop\n", ""), "gh": (1, "", "unused")})
        self.assertEqual(r, {"ok": True, "branch": "develop", "source": "origin/HEAD"})

    def test_origin_head_branch_with_slash(self):
        r = self._handle({"git": (0, "origin/release/2.x\n", ""), "gh": (1, "", "")})
        self.assertEqual(r["branch"], "release/2.x")

    def test_gh_fallback(self):
        r = self._handle({"git": (128, "", "fatal: not a symbolic ref"), "gh": (0, "trunk\n", "")})
        self.assertEqual(r, {"ok": True, "branch": "trunk", "source": "gh repo view"})

    def test_unresolvable_is_error_naming_attempts(self):
        r = self._handle({"git": (128, "", "fatal: not a symbolic ref"), "gh": (1, "", "not authenticated")})
        self.assertFalse(r["ok"])
        self.assertNotIn("branch", r)
        self.assertIn("refs/remotes/origin/HEAD", r["output"])
        self.assertIn("gh repo view", r["output"])
        self.assertIn("not authenticated", r["output"])

    def test_gh_missing_is_error(self):
        r = self._handle({"git": (128, "", "fatal"), "gh": (0, "x", "")}, gh_present=False)
        self.assertFalse(r["ok"])
        self.assertIn("gh not installed", r["output"])

    def test_gh_empty_output_is_error(self):
        r = self._handle({"git": (128, "", "fatal"), "gh": (0, "\n", "")})
        self.assertFalse(r["ok"])


if __name__ == "__main__":
    unittest.main()

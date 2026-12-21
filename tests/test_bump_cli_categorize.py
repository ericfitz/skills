# tests/test_bump_cli_categorize.py
import tempfile
import unittest
from pathlib import Path

from bumplib import orchestrate


def _rec(name, current, latest, bump, **kw):
    return {
        "name": name,
        "current": current,
        "latest": latest,
        "wanted": kw.get("wanted", latest),
        "bump": bump,
        "kind": kw.get("kind", "direct"),
        "location": kw.get("location", "manifest"),
        "pinned": kw.get("pinned", False),
        "ecosystem": kw.get("ecosystem", ""),
        "meta": kw.get("meta", {}),
    }


class TestCategorizePayload(unittest.TestCase):
    def test_buckets_split_correctly(self):
        payload = {
            "updates": [
                _rec("eslint", "9.38.0", "9.39.2", "minor"),
                _rec("typescript", "5.8.0", "6.0.0", "major"),
                _rec("local/mod", "1.0.0", "1.1.0", "minor"),
            ],
            "advisories": [],
            "replaceTargets": [{"project": ".", "name": "local/mod"}],
        }
        # tempfile root: no CLAUDE.md / .bump-config.json, so disk merge is a no-op.
        with tempfile.TemporaryDirectory() as td:
            out = orchestrate.categorize_payload(payload, root=td)
        self.assertEqual(len(out.safe), 1)
        self.assertEqual(out.safe[0]["name"], "eslint")
        self.assertEqual(len(out.needsPlan), 1)
        self.assertEqual(out.needsPlan[0]["name"], "typescript")
        self.assertEqual(len(out.skipped), 1)
        self.assertEqual(out.skipped[0]["name"], "local/mod")
        self.assertEqual(len(out.securityFixes), 0)

    def test_security_advisory_bucketed(self):
        payload = {
            "updates": [_rec("qs", "6.14.1", "6.14.2", "patch")],
            "advisories": [
                {
                    "package": "qs",
                    "ecosystem": "node",
                    "severity": "HIGH",
                    "current": "6.14.1",
                    "fixed": "6.14.2",
                    "ids": ["CVE-1"],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            out = orchestrate.categorize_payload(payload, root=td)
        self.assertEqual(len(out.securityFixes), 1)
        self.assertEqual(out.securityFixes[0]["name"], "qs")

    def test_passed_exclude_and_disk_merge(self):
        payload = {
            "updates": [_rec("lodash", "4.17.20", "4.17.21", "patch")],
            "advisories": [],
            "exclude": ["lodash"],
        }
        with tempfile.TemporaryDirectory() as td:
            out = orchestrate.categorize_payload(payload, root=td)
        self.assertEqual(len(out.needsPlan), 1)
        self.assertIn("Excluded", out.needsPlan[0]["reason"])

    def test_empty_payload_yields_empty_categories(self):
        with tempfile.TemporaryDirectory() as td:
            out = orchestrate.categorize_payload({"updates": [], "advisories": []}, root=td)
        self.assertEqual(out.securityFixes, [])
        self.assertEqual(out.safe, [])
        self.assertEqual(out.needsPlan, [])
        self.assertEqual(out.skipped, [])

    def test_disk_config_exclusions_merge(self):
        import json

        with tempfile.TemporaryDirectory() as td:
            (Path(td) / ".bump-config.json").write_text(
                json.dumps({"exclude": ["lodash"], "hold": {"react": "pinned to 17"}})
            )
            payload = {
                "updates": [_rec("lodash", "4.17.20", "4.17.21", "patch"), _rec("react", "17.0.2", "17.0.3", "patch")],
                "advisories": [],
            }
            out = orchestrate.categorize_payload(payload, root=td)
            names = {i["name"]: i["reason"] for i in out.needsPlan}
            self.assertIn("lodash", names)
            self.assertIn("react", names)
            self.assertEqual(len(out.safe), 0)

    def _categorize(self, payload):
        with tempfile.TemporaryDirectory() as td:
            return orchestrate.categorize_payload(payload, root=td)

    def test_payload_without_projects_defaults_to_the_root(self):
        payload = {
            "updates": [_rec("qs", "6.14.1", "6.14.2", "patch", location="package.json")],
            "advisories": [
                {
                    "package": "qs",
                    "ecosystem": "node",
                    "severity": "HIGH",
                    "current": "6.14.1",
                    "fixed": "6.14.2",
                    "ids": ["CVE-1"],
                    "location": "sub/package.json",
                }
            ],
        }
        out = self._categorize(payload)
        self.assertEqual([(i["name"], i["project"]) for i in out.safe], [("qs", ".")])
        self.assertEqual([i["project"] for i in out.needsPlan], ["sub"])
        self.assertEqual(self._categorize({**payload, "projects": []}), out)

    def test_projects_from_several_ecosystems_merge_by_dir(self):
        payload = {
            "updates": [
                _rec("nltk", "3.10.0", "3.10.1", "patch", location="sub/uv.lock"),
                _rec("qs", "6.14.1", "6.14.2", "patch", location="web/package.json"),
            ],
            "advisories": [],
            "projects": [
                {"dir": ".", "members": ["."]},
                {"dir": "sub", "members": ["sub"]},
                {"dir": ".", "members": [".", "web"]},
            ],
        }
        out = self._categorize(payload)
        self.assertEqual({i["name"]: i["project"] for i in out.safe}, {"nltk": "sub", "qs": "."})

    def test_unrecognized_projects_shapes_are_rejected(self):
        for bad in (
            "sub",
            {"dir": "."},
            [{"dir": "."}],
            [{"dir": 1, "members": []}],
            [{"dir": ".", "members": "."}],
            ["sub"],
        ):
            with self.subTest(bad), self.assertRaises(ValueError):
                self._categorize({"updates": [], "advisories": [], "projects": bad})

    def test_cli_categorize_dispatch(self):
        import importlib
        import io
        import json
        from unittest import mock

        bump_cli = importlib.import_module("bump")
        payload = io.StringIO(json.dumps({"updates": [], "advisories": []}))
        buf = io.StringIO()
        with mock.patch("sys.stdin", payload), mock.patch("sys.stdout", buf):
            rc = bump_cli.main(["categorize"])
        self.assertEqual(rc, 0)
        result = json.loads(buf.getvalue())
        for k in ("securityFixes", "safe", "needsPlan", "skipped"):
            self.assertIn(k, result)
            self.assertEqual(result[k], [])

    def test_cli_categorize_reads_the_top_level_from_a_subdirectory(self):
        import importlib
        import io
        import json
        import os
        import subprocess
        from unittest import mock

        bump_cli = importlib.import_module("bump")
        payload = {"updates": [_rec("eslint", "9.38.0", "9.39.2", "minor")], "advisories": []}
        with tempfile.TemporaryDirectory() as td:
            top = Path(td).resolve()
            subprocess.run(["git", "init", "-q"], cwd=top, check=True)
            (top / "CLAUDE.md").write_text("## Bump Exclusions\n- eslint\n", encoding="utf-8")
            (top / "src").mkdir()
            old = os.getcwd()
            os.chdir(top / "src")
            try:
                buf = io.StringIO()
                with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), mock.patch("sys.stdout", buf):
                    self.assertEqual(bump_cli.main(["categorize"]), 0)
            finally:
                os.chdir(old)
        result = json.loads(buf.getvalue())
        self.assertEqual(result["safe"], [])  # without the top level's exclusion eslint would be safe
        self.assertEqual([r["name"] for r in result["needsPlan"]], ["eslint"])


if __name__ == "__main__":
    unittest.main()

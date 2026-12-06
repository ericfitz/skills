# tests/test_openapi_findspecs.py
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "test-api-workflows" / "scripts"))

import find_specs

MINIMAL_OPENAPI_YAML = """openapi: 3.1.0
info:
  title: t
  version: "1"
paths: {}
"""

MINIMAL_ARAZZO_YAML = """arazzo: 1.0.1
info:
  title: t
  version: "1"
sourceDescriptions:
  - name: api
    url: openapi.yaml
    type: openapi
workflows:
  - workflowId: w1
    steps:
      - stepId: s1
        operationId: op1
"""


class TempTree(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p


class TestCandidateSearch(TempTree):
    def test_finds_yaml_openapi3(self):
        self.write("api/openapi.yaml", MINIMAL_OPENAPI_YAML)
        found = find_specs.find_candidate_files(self.root, "openapi")
        self.assertEqual([p.name for p in found], ["openapi.yaml"])

    def test_finds_json_openapi3(self):
        self.write("spec.json", json.dumps({"openapi": "3.0.3", "info": {"title": "t", "version": "1"}, "paths": {}}))
        found = find_specs.find_candidate_files(self.root, "openapi")
        self.assertEqual([p.name for p in found], ["spec.json"])

    def test_finds_arazzo_yaml(self):
        self.write("arazzo.yaml", MINIMAL_ARAZZO_YAML)
        found = find_specs.find_candidate_files(self.root, "arazzo")
        self.assertEqual([p.name for p in found], ["arazzo.yaml"])

    def test_ignores_non_yaml_json_files(self):
        self.write("README.md", "openapi: 3.1.0\n")
        self.assertEqual(find_specs.find_candidate_files(self.root, "openapi"), [])

    def test_excluded_dirs_are_skipped(self):
        self.write("node_modules/dep/openapi.yaml", MINIMAL_OPENAPI_YAML)
        self.assertEqual(find_specs.find_candidate_files(self.root, "openapi"), [])

    @unittest.skipUnless(shutil.which("rg"), "rg not installed")
    def test_gitignored_files_skipped_with_rg(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.write(".gitignore", "generated/\n")
        self.write("generated/openapi.yaml", MINIMAL_OPENAPI_YAML)
        self.write("openapi.yaml", MINIMAL_OPENAPI_YAML)
        found = find_specs.find_candidate_files(self.root, "openapi")
        self.assertEqual([str(p.relative_to(self.root)) for p in found], ["openapi.yaml"])


class TestVerify(TempTree):
    def _no_validators(self):
        # Hide vacuum/redocly/spectral so the structural branch runs.
        return patch.object(find_specs.shutil, "which", lambda name: None)

    def test_structural_accepts_minimal_openapi(self):
        p = self.write("openapi.yaml", MINIMAL_OPENAPI_YAML)
        with self._no_validators():
            entry = find_specs.verify(p, self.root, "openapi")
        self.assertTrue(entry["valid"])
        self.assertEqual(entry["validator"], "structural")
        self.assertEqual(entry["marker"], "openapi-3.1.0")
        self.assertEqual(entry["path"], "openapi.yaml")

    def test_structural_accepts_minimal_arazzo(self):
        p = self.write("arazzo.yaml", MINIMAL_ARAZZO_YAML)
        with self._no_validators():
            entry = find_specs.verify(p, self.root, "arazzo")
        self.assertTrue(entry["valid"])
        self.assertEqual(entry["marker"], "arazzo-1.0.1")

    def test_structural_rejects_marker_without_structure(self):
        # e.g. a dependency pin that matched the grep marker
        p = self.write("deps.json", json.dumps({"openapi": "3.1.0"}))
        with self._no_validators():
            entry = find_specs.verify(p, self.root, "openapi")
        self.assertFalse(entry["valid"])
        self.assertEqual(entry["validator"], "structural")

    def test_unparseable_candidate_is_invalid_not_fatal(self):
        p = self.write("bad.yaml", "openapi: 3.1.0\n\t: {broken")
        with self._no_validators():
            entry = find_specs.verify(p, self.root, "openapi")
        self.assertFalse(entry["valid"])
        self.assertIn("parse", entry["detail"])

    def test_external_validator_verdict_wins(self):
        p = self.write("openapi.yaml", MINIMAL_OPENAPI_YAML)
        bindir = self.root / "bin"
        bindir.mkdir()
        stub = bindir / "vacuum"
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        with patch.dict(os.environ, {"PATH": str(bindir)}):
            entry = find_specs.verify(p, self.root, "openapi")
        self.assertEqual(entry["validator"], "vacuum")
        self.assertFalse(entry["valid"])


class TestValidatorSelection(TempTree):
    def _stubs(self, *names):
        bindir = self.root / "bin"
        bindir.mkdir()
        for name in names:
            stub = bindir / name
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        return {"PATH": str(bindir)}

    def test_vacuum_judges_openapi_only(self):
        kinds = {name: kinds for name, kinds, _build in find_specs.VALIDATORS}
        self.assertEqual(kinds["vacuum"], ("openapi",))

    def test_vacuum_is_preferred_for_openapi(self):
        p = self.write("openapi.yaml", MINIMAL_OPENAPI_YAML)
        with patch.dict(os.environ, self._stubs("vacuum", "redocly", "spectral")):
            entry = find_specs.verify(p, self.root, "openapi")
        self.assertEqual(entry["validator"], "vacuum")

    def test_arazzo_skips_vacuum_and_uses_redocly_when_both_are_installed(self):
        p = self.write("arazzo.yaml", MINIMAL_ARAZZO_YAML)
        with patch.dict(os.environ, self._stubs("vacuum", "redocly", "spectral")):
            entry = find_specs.verify(p, self.root, "arazzo")
        self.assertEqual(entry["validator"], "redocly")

    def test_arazzo_with_only_vacuum_stays_structural(self):
        p = self.write("arazzo.yaml", MINIMAL_ARAZZO_YAML)
        with patch.dict(os.environ, self._stubs("vacuum")):
            entry = find_specs.verify(p, self.root, "arazzo")
        self.assertEqual((entry["validator"], entry["valid"]), ("structural", True))


class TestSpectralRuleset(unittest.TestCase):
    """spectral has no default ruleset: find_specs passes the bundled one."""

    RULESETS = REPO / "test-api-workflows" / "references" / "spectral"

    def _argv(self):
        build = {name: build for name, _kinds, build in find_specs.VALIDATORS}["spectral"]
        return build(Path("/some/openapi.yaml"))

    def test_spectral_argv_passes_the_bundled_openapi_ruleset(self):
        argv = self._argv()
        self.assertEqual(argv[:2], ["spectral", "lint"])
        self.assertEqual(argv[-1], "/some/openapi.yaml")
        self.assertIn("--ruleset", argv)
        ruleset = Path(argv[argv.index("--ruleset") + 1])
        self.assertTrue(ruleset.is_absolute())
        self.assertTrue(ruleset.is_file())
        self.assertEqual(ruleset.resolve(), (self.RULESETS / "openapi.spectral.yaml").resolve())

    def test_ruleset_path_does_not_depend_on_cwd(self):
        here = os.getcwd()
        try:
            with tempfile.TemporaryDirectory() as other:
                os.chdir(other)
                argv = self._argv()
        finally:
            os.chdir(here)
        self.assertTrue(Path(argv[argv.index("--ruleset") + 1]).is_file())

    def test_bundled_rulesets_extend_the_spectral_presets(self):
        for name, preset in (("openapi", "spectral:oas"), ("arazzo", "spectral:arazzo")):
            doc = yaml.safe_load((self.RULESETS / f"{name}.spectral.yaml").read_text(encoding="utf-8"))
            self.assertEqual(doc, {"extends": [preset]}, name)


class TestSpectralProse(unittest.TestCase):
    PLUGIN = REPO / "test-api-workflows"

    def _flat(self, rel):
        return " ".join((self.PLUGIN / rel).read_text(encoding="utf-8").split())

    def test_init_says_spectral_runs_with_the_bundled_openapi_ruleset(self):
        text = self._flat("skills/init/SKILL.md")
        self.assertIn(
            "`spectral` runs with the plugin's bundled "
            "`${CLAUDE_PLUGIN_ROOT}/references/spectral/openapi.spectral.yaml` ruleset",
            text,
        )

    def test_arazzo_prefers_redocly_and_uses_the_bundled_arazzo_ruleset(self):
        text = self._flat("skills/arazzo/SKILL.md")
        for needle in (
            "preferring `redocly` when both are",
            "`${CLAUDE_PLUGIN_ROOT}/references/spectral/arazzo.spectral.yaml`",
            "Never write a ruleset file anywhere.",
            "so after `redocly` also run the structural self-check of step 3",
            "so after `spectral` also run the structural self-check of step 3",
            "state explicitly which external validator ran (`redocly` or `spectral`), or that none did",
        ):
            self.assertIn(needle, text, needle)
        self.assertNotIn("state explicitly that no external validator ran", text)
        self.assertNotIn("lint it with", text)

    def test_requirements_describe_the_bundled_rulesets(self):
        reqs = json.loads((self.PLUGIN / "requirements.json").read_text(encoding="utf-8"))
        why = {t["name"]: t["why"] for t in reqs["tools"]}["spectral"]
        self.assertIn("bundled rulesets", why)
        self.assertNotIn("lint it with --ruleset", why)


class TestDiscoverAndMain(TempTree):
    def test_ordering_valid_first_then_shallow(self):
        self.write("deep/nested/openapi.yaml", MINIMAL_OPENAPI_YAML)
        self.write("openapi.json", json.dumps({"openapi": "3.0.0"}))  # invalid
        self.write("openapi.yaml", MINIMAL_OPENAPI_YAML)
        with patch.object(find_specs.shutil, "which", lambda name: None):
            result = find_specs.discover(self.root)
        paths = [e["path"] for e in result["openapi"]]
        self.assertEqual(paths, ["openapi.yaml", str(Path("deep/nested/openapi.yaml")), "openapi.json"])

    def test_empty_tree_exits_zero_with_empty_lists(self):
        proc = subprocess.run(
            [sys.executable, str(REPO / "test-api-workflows" / "scripts" / "find_specs.py"), str(self.root)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data, {"openapi": [], "arazzo": []})

    def test_find_specs_defaults_to_the_top_level(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.write("openapi.yaml", MINIMAL_OPENAPI_YAML)
        nested = self.root / "sub" / "dir"
        nested.mkdir(parents=True)
        proc = subprocess.run(
            [sys.executable, str(REPO / "test-api-workflows" / "scripts" / "find_specs.py")],
            capture_output=True,
            text=True,
            cwd=nested,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([e["path"] for e in json.loads(proc.stdout)["openapi"]], ["openapi.yaml"])

    def test_a_root_that_is_not_a_directory_is_exit_two_with_one_json_error(self):
        proc = subprocess.run(
            [sys.executable, str(REPO / "test-api-workflows" / "scripts" / "find_specs.py"), str(self.root / "nope")],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("not a directory", json.loads(proc.stderr)["error"])


if __name__ == "__main__":
    unittest.main()

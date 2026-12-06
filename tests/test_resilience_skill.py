"""The resilience SKILL.md prose, registration, and the scan-worklist-check-report chain."""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

import resilience_fixtures as fixtures
from depscanlib.report import build_scan
from reportlib.inputs import Artifact
from resiliencelib.check import check_contract
from resiliencelib.evidence import build_worklist
from resiliencelib.modes import load_modes
from resiliencelib.render import CHECKED_LINE, render_resilience

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "discover" / "skills" / "resilience" / "SKILL.md"
ROOT_REF = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}(/[A-Za-z0-9_./-]+)")

PHRASES = (
    "read-only",
    "`synthesize`",
    "by name",
    "`needs_sweep`",
    "`sweep_limits`",
    "`source: llm`",
    "`confidence: low`",
    "never counted as a gap",
    "`not_assessable`",
    "predates",
    "does not concern this dependency",
    "never a secret value",
    "expected signal",
)
PATHS = (
    "scripts/depscan.py",
    "scripts/resilience_evidence.py",
    "scripts/resilience_check.py",
    "scripts/resilience_report.py",
    "scripts/validate.py",
    "references/failure-modes.json",
    "references/handling-signatures.md",
    "references/contracts/resilience.schema.json",
    "references/contracts/examples/resilience.example.json",
)


def _text():
    return re.sub(r"\s+", " ", SKILL.read_text(encoding="utf-8")).lower()


class TestSkillProse(unittest.TestCase):
    def test_required_phrases(self):
        text = _text()
        for phrase in PHRASES:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)

    def test_report_command_passes_the_checker_inputs(self):
        text = re.sub(r"\s+", " ", SKILL.read_text(encoding="utf-8"))
        self.assertIn(
            "resilience_report.py <resilience.json> --synthesis <synthesis> --depscan <scan>",
            text,
        )

    def test_worklist_command_redirects_into_the_scratch_dir(self):
        text = SKILL.read_text(encoding="utf-8")
        self.assertIn("runfiles.py scratch [path] --run <run_id> --skill discover:resilience", text)
        self.assertRegex(text, r"resilience_evidence\.py [^\n]*> <scratch>/worklist\.json")

    def test_finding_fields_copied_from_the_worklist(self):
        text = _text()
        for phrase in (
            "`dependency_name`",
            "`failure_mode`",
            "`requirement.source` and `requirement.conditions`",
            "`requirement.description` is required by the schema",
            "never copy `baseline` itself",
            "check the exit code",
            "`contract_version`",
            "`target`",
            "`ref`",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)

    def test_status_floor_is_stated(self):
        text = _text()
        for phrase in (
            "`gap` is invalid when the item's `floor_evidence` is true",
            "`covered` and `partial` need at least one `handling` item",
            "`gap` and `not_assessable` must have none",
            "only when `unscanned_language` is true and there is no handling",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)

    def test_proposed_means_not_in_the_failure_mode_table(self):
        text = _text()
        self.assertIn("a mode not in `failure-modes.json`", text)
        self.assertNotIn("the baseline does not list", text)

    def test_required_plugin_root_paths(self):
        text = SKILL.read_text(encoding="utf-8")
        for path in PATHS:
            with self.subTest(path=path):
                self.assertIn("${CLAUDE_PLUGIN_ROOT}/" + path, text)

    def test_frontmatter(self):
        head = SKILL.read_text(encoding="utf-8").split("---")[1]
        self.assertIn("name: resilience\n", head)
        desc = next(line for line in head.splitlines() if line.startswith("description:"))
        self.assertIn("read-only", desc.lower())
        self.assertIn("discover:resilience contract", desc)
        self.assertNotIn("version:", head)
        self.assertNotIn("disable-model-invocation:", head)

    def test_skill_never_runs_another_plugins_script_by_path(self):
        refs = ROOT_REF.findall(SKILL.read_text(encoding="utf-8"))
        self.assertTrue(refs)
        for ref in refs:
            with self.subTest(ref=ref):
                self.assertTrue((REPO / "discover" / ref.lstrip("/")).exists(), ref)

    def test_every_script_step_shows_the_full_command(self):
        text = SKILL.read_text(encoding="utf-8")
        for script in ("depscan.py", "resilience_evidence.py", "resilience_check.py", "resilience_report.py"):
            self.assertIn(f"uv run --script ${{CLAUDE_PLUGIN_ROOT}}/scripts/{script} ", text, script)

    def test_sweep_entry_shape_and_checker_recovery_are_stated(self):
        flat = " ".join(SKILL.read_text(encoding="utf-8").split())
        self.assertIn('{"dependency_id": ..., "files": [...], "truncated": true|false}', flat)
        self.assertIn("exactly once, even when no file was read", flat)
        self.assertIn("Exit 2 is not a contract error", flat)
        self.assertIn("stop and report the checker's lines", flat)

    def test_synthesis_digest_is_stated(self):
        flat = " ".join(SKILL.read_text(encoding="utf-8").split())
        self.assertIn("`inputs.synthesis_sha256` is the SHA-256 of the `<synthesis>` file's bytes", flat)

    def test_never_says_subagent(self):
        self.assertNotIn("subagent", _text())


class TestPipeline(unittest.TestCase):
    def test_scan_worklist_check_report_on_the_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = fixtures.build_fixture(Path(tmp).resolve())
            modes = load_modes()
            scan = build_scan(root)
            worklist = build_worklist(fixtures.synthesis(root), scan, modes)
            doc = fixtures.contract(root)
            self.assertEqual(check_contract(doc, worklist, scan, root, modes), [])
            text = json.dumps(doc, ensure_ascii=False, indent=2)
            artifact = Artifact(
                "resilience.json",
                Path(root) / "resilience.json",
                hashlib.sha256(text.encode()).hexdigest(),
                "application/json",
                text,
                doc,
            )
            html = render_resilience(artifact, modes)
            for finding in doc["findings"]:
                with self.subTest(finding=finding["id"]):
                    self.assertIn(finding["id"], html)

    def test_cli_scripts_in_skill_order(self):
        scripts = REPO / "discover" / "scripts"
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            root = fixtures.build_fixture(tmp / "repo")
            synthesis = tmp / "synthesis.json"
            synthesis.write_text(json.dumps(fixtures.synthesis(root)), encoding="utf-8")

            def run(name, *args):
                return subprocess.run(
                    [sys.executable, str(scripts / name), *map(str, args)], capture_output=True, text=True
                )

            opened = run("runfiles.py", "open", root, "--skill", "discover:resilience")
            self.assertEqual(opened.returncode, 0, opened.stderr)
            scan = run("depscan.py", "--run", json.loads(opened.stdout)["run_id"])
            self.assertEqual(scan.returncode, 0, scan.stderr)
            depscan = Path(scan.stdout.strip().splitlines()[-1])
            self.assertTrue(depscan.is_file())
            worklist = run("resilience_evidence.py", synthesis, depscan)
            self.assertEqual(worklist.returncode, 0, worklist.stderr)
            (tmp / "worklist.json").write_text(worklist.stdout, encoding="utf-8")
            listed = json.loads(worklist.stdout)
            self.assertEqual(listed["target"], fixtures.synthesis(root)["target"])
            self.assertTrue(listed["items"])
            self.assertEqual(
                {i["id"] for i in listed["items"]},
                {f["id"] for f in fixtures.contract(root)["findings"] if not f["proposed"]},
            )
            resilience = tmp / "resilience.json"
            resilience.write_text(json.dumps(fixtures.contract(root, synthesis)), encoding="utf-8")
            check = run("resilience_check.py", resilience, synthesis, depscan)
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            out = tmp / "r.html"
            report = run(
                "resilience_report.py", resilience, "--synthesis", synthesis, "--depscan", depscan, "--out", out
            )
            self.assertEqual(report.returncode, 0, report.stdout + report.stderr)
            self.assertIn(CHECKED_LINE, out.read_text(encoding="utf-8"))


class TestRegistration(unittest.TestCase):
    def test_readme_bullet_and_plugin_count(self):
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        bullet = next(line for line in readme.splitlines() if line.startswith("- **resilience**"))
        self.assertIn("expected signal", bullet)
        self.assertIn("Eleven plugins", readme)


class TestArchitectureAndRequirements(unittest.TestCase):
    def setUp(self):
        self.arch = (REPO / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")

    def test_graph_node_and_edge(self):
        self.assertIn('x_res["resilience"]', self.arch)
        self.assertIn('x_synth -- "synthesis" --> x_res', self.arch)

    def test_catalog_row(self):
        row = next(line for line in self.arch.splitlines() if line.startswith("| `resilience` |"))
        for token in ("`resilience` contract", "`synthesis`", "`depscan.py` index", "synthesis.exposure.json"):
            self.assertIn(token, row)

    def test_entry_point_row(self):
        rows = [line for line in self.arch.splitlines() if "/discover:resilience" in line]
        self.assertTrue(any(line.startswith("| Find monitoring and resilience gaps |") for line in rows))

    def test_requirements_uv_why_names_resilience(self):
        reqs = json.loads((REPO / "discover" / "requirements.json").read_text(encoding="utf-8"))
        tools = [t for t in reqs["tools"] if t["name"] == "uv"]
        self.assertEqual(len(tools), 1)
        self.assertIn("resilience", tools[0]["why"])


if __name__ == "__main__":
    unittest.main()

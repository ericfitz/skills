# tests/test_dependency_model_dynamic_loading.py
import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

import depgraph
from depgraphlib.health import derive_health
from depscanlib.report import build_scan
from repobuilder import build_repo
from schema_check import validate

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "tests" / "fixtures" / "dependency_model" / "dynamic_loading"
CONTRACTS = REPO / "discover" / "references" / "contracts"

PLUGINS_PY = 'import importlib\n\n\ndef load(name):\n    return importlib.import_module("acme_plugins." + name)\n'
TREE = {"worker/plugins.py": PLUGINS_PY, "worker/app.py": "import requests\n"}


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def health_for(envelope):
    with tempfile.TemporaryDirectory() as tmp:
        env, topo = Path(tmp, "package.json"), Path(tmp, "topology.json")
        env.write_text(json.dumps(envelope))
        topo.write_text((FIXTURES / "topology.json").read_text(encoding="utf-8"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = depgraph.main([str(env), "--topology", str(topo)])
        assert code == 0
    document = json.loads(out.getvalue())
    return derive_health(document)


class TestDynamicLoadingThroughHealth(unittest.TestCase):
    def test_fixture_envelope_is_a_valid_discovery_contract(self):
        schema = json.loads((CONTRACTS / "discovery.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(validate(load("package.json"), schema, base_dir=CONTRACTS), [])

    def test_every_fixture_loading_site_is_a_first_party_scan_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            findings = build_scan(build_repo(tmp, TREE))["findings"]
        recorded = {f"{r['file']}:{r['line']}" for r in findings["dynamic_loads"] if r["path_class"] == "first-party"}
        for dep in load("package.json")["categories"]["package"]["dependencies"]:
            for site in dep["details"].get("loading_sites", []):
                for item in site["evidence"]:
                    self.assertIn(item, recorded)

    def test_dynamic_package_yields_a_condition_and_bundled_yields_none(self):
        result = health_for(load("package.json"))
        self.assertEqual([h["service_id"] for h in result["health"]], ["component:worker"])
        [condition] = result["health"][0]["conditions"]
        self.assertEqual(condition["kind"], "presence")
        self.assertEqual(condition["subject_id"], "package:acme-plugins-1.2.0")
        self.assertIsNone(condition["expectation"])
        self.assertEqual(condition["required_for"], ["component:worker"])
        self.assertEqual(condition["evidence"], ["worker/plugins.py:5"])
        self.assertEqual(result["unattached"], [])

    def test_without_the_loading_site_there_is_no_condition(self):
        envelope = copy.deepcopy(load("package.json"))
        for dep in envelope["categories"]["package"]["dependencies"]:
            dep["details"].pop("loading_sites", None)
        self.assertEqual(health_for(envelope), {"health": [], "unattached": []})


if __name__ == "__main__":
    unittest.main()

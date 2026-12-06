# tests/test_depgraph_cli.py
import json
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from depgraph_fixtures import build_run, run_depgraph
from stderr_json import last_error

ENVELOPE = {"categories": {"service": {"status": "discovered", "assumptions": [], "dependencies": []}}}


def run(topology):
    """Run depgraph on a run holding one empty envelope and ``topology``; return (code, document, stderr)."""
    return run_depgraph(build_run([ENVELOPE], topology))


class TopologyErrorsTest(unittest.TestCase):
    def assert_exit_2(self, topology):
        code, _, err = run(topology)
        self.assertEqual(code, 2)
        self.assertIn("component ids", json.loads(err)["error"])

    def test_topology_not_an_object(self):
        code, _, err = run([])
        self.assertEqual(code, 2)
        self.assertIn("topology", json.loads(err)["error"])

    def test_component_name_null(self):
        self.assert_exit_2({"components": [{"name": None}]})

    def test_component_name_empty_slug(self):
        self.assert_exit_2({"components": [{"name": "!!"}]})

    def test_component_id_collision(self):
        self.assert_exit_2({"components": [{"name": "a b"}, {"name": "a-b"}]})

    def test_valid_topology_exits_0(self):
        code, out, _ = run({"components": [{"name": "migrate / dbtool"}]})
        self.assertEqual(code, 0)
        self.assertEqual(out["components"][0]["id"], "component:migrate-dbtool")


class UsedByErrorsTest(unittest.TestCase):
    def run_with(self, used_by):
        envelope = {
            "categories": {
                "service": {
                    "status": "discovered",
                    "assumptions": [],
                    "dependencies": [
                        {"id": "service:pg", "name": "pg", "lifecycle": "run", "details": {"used_by": used_by}}
                    ],
                }
            }
        }
        code, _, err = run_depgraph(build_run([envelope]))
        return code, err

    def test_bare_string_entry_rejected(self):
        code, err = self.run_with(["component:api"])
        self.assertEqual(code, 2)
        last_error(err, only=True)

    def test_missing_component_id_rejected(self):
        code, err = self.run_with([{"evidence": ["a:1"]}])
        self.assertEqual(code, 2)
        self.assertIn("component_id", json.loads(err)["error"])

    def test_duplicate_component_names_agree_with_ids(self):
        code, out, _ = run({"components": [{"name": "api"}, {"name": "api"}]})
        self.assertEqual(code, 0)
        doc = out
        self.assertEqual(len(doc["components"]), 1)
        self.assertEqual(len([n for n in doc["graph"]["nodes"] if n["category"] == "component"]), 1)

    def test_duplicate_components_merge_and_a_role_conflict_is_reported(self):
        code, out, err = run(
            {
                "components": [
                    {"name": "api", "role": "http", "evidence": ["cmd/api/main.go:1"]},
                    {"name": "api", "role": "grpc", "evidence": ["deploy/api.yaml:3"]},
                ]
            }
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            out["components"],
            [
                {
                    "id": "component:api",
                    "name": "api",
                    "role": "http",
                    "evidence": ["cmd/api/main.go:1", "deploy/api.yaml:3"],
                }
            ],
        )
        self.assertIn("'api'", err)
        self.assertIn("'grpc'", err)


class ScanProvenanceTest(unittest.TestCase):
    def run_with(self, scan):
        envelope = {
            "scan": scan,
            "categories": {"service": {"status": "discovered", "assumptions": [], "dependencies": []}},
        }
        return run_depgraph(build_run([envelope]))

    def test_invalid_scan_provenance_exits_2(self):
        code, _, err = self.run_with({"scan_version": "1.3.0", "confidence": "medium"})
        self.assertEqual(code, 2)
        message = json.loads(err)["error"]
        self.assertIn("invalid scan provenance", message)
        self.assertIn("service", message)

    def test_provenance_reaches_the_document(self):
        code, out, _ = self.run_with({"scan_version": "1.3.0", "confidence": "partial"})
        self.assertEqual(code, 0)
        self.assertEqual(out["inventory"]["provenance"], {"service": {"confidence": "partial"}})


if __name__ == "__main__":
    unittest.main()

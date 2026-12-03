# tests/test_depmodel_validate.py
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "discover" / "scripts" / "validate.py"
sys.path.insert(0, str(REPO / "discover" / "scripts"))

from validate import validate as validate_instance

EXAMPLES = REPO / "discover" / "references" / "contracts" / "examples"


def run(contract, path):
    return subprocess.run([sys.executable, str(SCRIPT), contract, str(path)], capture_output=True, text=True)


def errors(result):
    """The violations from a failed run: one {"errors": [...]} object on stderr, nothing on stdout."""
    assert result.stdout == "", result.stdout
    return json.loads(result.stderr)["errors"]


class ValidateCliTest(unittest.TestCase):
    def test_valid_examples(self):
        for contract, name in (("discovery", "service"), ("synthesis", "synthesis")):
            with self.subTest(contract):
                self.assertEqual(run(contract, EXAMPLES / f"{name}.example.json").returncode, 0)

    def test_invalid_envelope_resolves_refs(self):
        doc = json.loads((EXAMPLES / "service.example.json").read_text())
        # error must come from inside the $ref'd service schema
        doc["categories"]["service"]["dependencies"][0].pop("name")
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps(doc))
            result = run("discovery", bad)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(any("name" in e for e in errors(result)))

    def test_stray_key_in_closed_object_fails(self):
        doc = json.loads((EXAMPLES / "synthesis.example.json").read_text())
        doc["graph"]["mermaid"] = "graph TD"
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps(doc))
            result = run("synthesis", bad)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(any("unexpected property 'mermaid'" in e for e in errors(result)))

    def service_doc_with(self, used_by):
        doc = json.loads((EXAMPLES / "service.example.json").read_text())
        doc["categories"]["service"]["dependencies"][0]["details"]["used_by"] = used_by
        return doc

    def run_doc(self, doc):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "doc.json"
            path.write_text(json.dumps(doc))
            return run("discovery", path)

    def test_min_items_rejects_empty_evidence(self):
        result = self.run_doc(self.service_doc_with([{"component_id": "component:api", "evidence": []}]))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(any("at least 1" in e for e in errors(result)))

    def test_max_items_rejects_a_longer_array(self):
        schema = {"type": "array", "maxItems": 1}
        self.assertEqual(validate_instance(["a", "b"], schema), ["$: expected at most 1 item"])

    def test_max_items_accepts_the_limit(self):
        schema = {"type": "array", "maxItems": 1}
        self.assertEqual(validate_instance(["a"], schema), [])
        self.assertEqual(validate_instance([], {"type": "array", "maxItems": 0}), [])

    def test_used_by_extra_property_rejected(self):
        result = self.run_doc(
            self.service_doc_with([{"component_id": "component:api", "evidence": ["a.go:1"], "role": "x"}])
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(any("unexpected property 'role'" in e for e in errors(result)))

    def test_used_by_valid_entry_accepted(self):
        result = self.run_doc(self.service_doc_with([{"component_id": "component:api", "evidence": ["a.go:1"]}]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unknown_contract(self):
        result = run("nope", EXAMPLES / "service.example.json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("unknown contract 'nope'", json.loads(result.stderr)["error"])

    def test_unreadable_file_is_a_json_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = run("discovery", Path(tmp) / "missing.json")
            broken = Path(tmp) / "broken.json"
            broken.write_text("{not json")
            invalid = run("discovery", broken)
        for result in (missing, invalid):
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("cannot read", json.loads(result.stderr)["error"])

    def test_wrong_argument_count_is_a_json_error(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "discovery"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("usage", json.loads(result.stderr)["error"])


if __name__ == "__main__":
    unittest.main()

# tests/test_exposure_contract.py
import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from schema_check import validate

REPO = Path(__file__).resolve().parents[1]
CONTRACTS = REPO / "discover" / "references" / "contracts"
EXAMPLE = CONTRACTS / "examples" / "exposure.example.json"
VALIDATE = REPO / "discover" / "scripts" / "validate.py"

SCHEMA = json.loads((CONTRACTS / "exposure.schema.json").read_text(encoding="utf-8"))
LINK = SCHEMA["properties"]["links"]["items"]["properties"]
EVIDENCE = LINK["evidence"]["items"]["properties"]


def _example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def _errors(doc):
    return validate(doc, SCHEMA, base_dir=CONTRACTS)


class TestExposureSchema(unittest.TestCase):
    def test_example_validates(self):
        self.assertEqual(_errors(_example()), [])

    def test_enums_are_pinned(self):
        self.assertEqual(SCHEMA["properties"]["journey_source"]["enum"], ["confirmed", "candidate"])
        self.assertEqual(LINK["status"]["enum"], ["reachable", "not_reached", "unresolved"])
        self.assertEqual(LINK["review"]["enum"], ["none", "corroborated", "uncorroborated"])
        self.assertEqual(LINK["unresolved"]["properties"]["end"]["enum"], ["entry_point", "dependency", "both"])
        self.assertEqual(EVIDENCE["outcome"]["enum"], ["path", "no_path", "unresolved"])
        journey = SCHEMA["properties"]["journeys"]["items"]["properties"]
        self.assertEqual(journey["business_criticality"]["enum"], ["critical", "high", "medium", "low"])
        self.assertEqual(journey["resolved_node"]["properties"]["resolved_by"]["enum"], ["heuristic", "llm"])

    def test_covered_by_must_be_empty(self):
        doc = _example()
        doc["links"][0]["covered_by"] = ["t"]
        self.assertNotEqual(_errors(doc), [])

    def test_unknown_link_status_is_rejected(self):
        doc = _example()
        doc["links"][0]["status"] = "maybe"
        self.assertNotEqual(_errors(doc), [])

    def test_closed_objects_reject_extra_keys(self):
        for path in (("journeys", 0), ("links", 0), ("links", 0, "evidence", 0)):
            doc = _example()
            node = doc
            for key in path:
                node = node[key]
            node["extra"] = 1
            self.assertNotEqual(_errors(doc), [], path)

    def test_statistics_agree_with_the_example(self):
        doc = _example()
        links = doc["statistics"]["links"]
        self.assertEqual(links["total"], len(doc["links"]))
        self.assertEqual(links["total"], links["reachable"] + links["not_reached"] + links["unresolved"])
        for status in ("reachable", "not_reached", "unresolved"):
            self.assertEqual(links[status], sum(1 for link in doc["links"] if link["status"] == status))
        journeys = doc["statistics"]["journeys"]
        self.assertEqual(journeys["total"], len(doc["journeys"]))
        self.assertEqual(journeys["total"], journeys["resolved"] + journeys["unresolved"])

    def test_example_shows_every_status_and_review(self):
        doc = _example()
        self.assertEqual({link["status"] for link in doc["links"]}, set(LINK["status"]["enum"]))
        reviews = {link["review"] for link in doc["links"]}
        self.assertTrue({"corroborated", "uncorroborated"} <= reviews)
        self.assertTrue(any(ev["structural_hint"] for link in doc["links"] for ev in link["evidence"]))

    def test_description_warns_not_reached_is_not_proof(self):
        text = SCHEMA["description"]
        self.assertIn("not_reached", text)
        self.assertIn("never proof of non-exposure", text)
        self.assertIn("possibly exposed", text)

    def test_missing_required_top_level_key_is_rejected(self):
        for key in SCHEMA["required"]:
            doc = copy.deepcopy(_example())
            del doc[key]
            self.assertNotEqual(_errors(doc), [], key)
        self.assertNotIn("ref", SCHEMA["required"])

    def test_validate_cli_accepts_the_example(self):
        proc = subprocess.run([sys.executable, str(VALIDATE), "exposure", str(EXAMPLE)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

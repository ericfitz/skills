"""Text checks for the discover:access-matrix skill and its reference."""

import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import discover_origins

DISCOVER = Path(__file__).resolve().parents[1] / "discover"


def read(rel):
    return (DISCOVER / rel).read_text(encoding="utf-8")


class TestAccessMatrixSkill(unittest.TestCase):
    def setUp(self):
        self.text = read("skills/access-matrix/SKILL.md")

    def test_frontmatter(self):
        self.assertIn("\nname: access-matrix\n", self.text)

    def test_required_terms(self):
        for term in (
            "allowed",
            "denied",
            "conditional",
            "unknown",
            "doc_code_conflict",
            "validate.py access-matrix",
            "--personas",
            "--journeys",
            "<run_dir>/access-matrix.json",
            "discover:personas",
            "discover:journeys",
            "kept",
        ):
            with self.subTest(term=term):
                self.assertIn(term, self.text)

    def test_absence_of_a_check_is_never_allowed(self):
        self.assertRegex(self.text, r"(?i)absence of a check is n(ever|ot)")

    def test_does_not_adjudicate(self):
        self.assertIn("do not adjudicate", self.text.lower())

    def test_no_test_integration_reference(self):
        self.assertNotIn("test-integration", self.text)

    def test_no_dependency_skill_reference(self):
        self.assertEqual(discover_origins.dependency_skill_refs(self.text), [])

    def test_rules_present(self):
        low = self.text.lower()
        for phrase in ("read-only", "never record a credential value", "no endpoint is called"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, low)
        self.assertIsNotNone(re.search(r"(?i)unknown. is a result", self.text))


class TestAccessSources(unittest.TestCase):
    def test_terms(self):
        low = read("references/access-sources.md").lower()
        for term in ("middleware", "row-level security", "basis", "no evidence, no verdict"):
            with self.subTest(term=term):
                self.assertIn(term, low)


class TestRegistration(unittest.TestCase):
    def test_profile_skills(self):
        self.assertIn("access-matrix", discover_origins.PROFILE_SKILLS)


if __name__ == "__main__":
    unittest.main()

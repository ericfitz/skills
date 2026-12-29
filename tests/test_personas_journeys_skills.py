"""Text checks for the discover:personas skill and the discover:journeys changes."""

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


def has_word(text, pattern):
    return re.search(pattern, text, re.IGNORECASE if "CI" not in pattern else 0) is not None


class TestPersonasSkill(unittest.TestCase):
    def setUp(self):
        self.text = read("skills/personas/SKILL.md")
        self.low = self.text.lower()

    def test_frontmatter(self):
        self.assertIn("\nname: personas\n", self.text)

    def test_required_terms(self):
        for term in (
            "human",
            "automation",
            "service account",
            "integration",
            "scheduled job",
            "API client",
            "read-only",
            "discover:stack",
            "discover:docs",
        ):
            with self.subTest(term=term):
                self.assertIn(term.lower(), self.low)

    def test_word_boundary_terms(self):
        for pattern in (r"\bCI\b", r"\bagents?\b"):
            with self.subTest(pattern=pattern):
                self.assertTrue(has_word(self.text, pattern), pattern)

    def test_word_boundary_check_rejects_substrings(self):
        self.assertFalse(has_word("special", r"\bCI\b"))
        self.assertFalse(has_word("magentas", r"\bagents?\b"))

    def test_literals(self):
        for term in (
            "assumptions[]",
            "validate.py personas --run <run_id>",
            "runfiles.py draft [path] --run <run_id> personas.json",
        ):
            with self.subTest(term=term):
                self.assertIn(term, self.text)

    def test_credential_rule(self):
        self.assertRegex(self.low, r"never record a credential value")

    def test_no_consumer_plugin(self):
        self.assertNotIn("test-integration", self.text)


class TestPersonaSources(unittest.TestCase):
    def test_terms(self):
        text = read("references/persona-sources.md")
        for term in ("CronJob", "ServiceAccount", "webhook", "starts an interaction"):
            with self.subTest(term=term):
                self.assertIn(term, text)


class TestJourneysSkill(unittest.TestCase):
    def setUp(self):
        self.text = read("skills/journeys/SKILL.md")

    def test_terms(self):
        for term in (
            "discover:personas",
            "persona_id",
            "clusters",
            "trimmed",
            "trim_reason",
            "validate.py journeys",
            "validate.py journeys --run <run_id>",
            "runfiles.py draft [path] --run <run_id> journeys.json",
            "The caller runs the confirmation gate",
        ):
            with self.subTest(term=term):
                self.assertIn(term, self.text)

    def test_forbidden(self):
        self.assertNotIn("at most 12", self.text)
        self.assertNotIn("test-integration", self.text)

    def test_step_order(self):
        cluster = self.text.index("**Cluster.**")
        review = self.text.index("**Review pass.**")
        validate = self.text.index("**Validate.**")
        self.assertLess(cluster, review)
        self.assertLess(review, validate)


class TestJourneySources(unittest.TestCase):
    def test_sections(self):
        text = read("references/journey-sources.md")
        self.assertIn("## Clustering", text)
        self.assertIn("## Review pass", text)
        self.assertNotIn("An internal cron task with no actor", text)


class TestOrigins(unittest.TestCase):
    def test_personas_in_profile_skills(self):
        self.assertIn("personas", discover_origins.PROFILE_SKILLS)


def test_journeys_saves_amended_personas_back_and_revalidates():
    body = " ".join(read("skills/journeys/SKILL.md").split())
    assert "`runfiles.py revise [path] --run <run_id> personas.json`, edit the draft it prints" in body
    assert "seal it with `validate.py personas --run <run_id>`" in body
    assert "--personas" not in body


if __name__ == "__main__":
    unittest.main()

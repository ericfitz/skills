"""User-invoked shortcut skills: each one chains skills of its own plugin, in a pinned order."""

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# The single statement of each shortcut's chain.
SHORTCUTS = {
    ("discover", "dependency-model"): ["discover:synthesize", "discover:dependency-report"],
    ("discover", "project-profile"): [
        "discover:stack",
        "discover:docs",
        "discover:personas",
        "discover:journeys",
        "discover:access-matrix",
        "discover:topology",
        "discover:project-report",
    ],
    ("report", "profile"): [
        "discover:stack",
        "discover:docs",
        "discover:personas",
        "discover:journeys",
        "discover:access-matrix",
        "discover:topology",
        "report:project",
    ],
    ("test-api-fuzzing", "api-fuzz"): [
        "test-api-fuzzing:init",
        "test-api-fuzzing:run",
        "test-api-fuzzing:report",
        "test-api-fuzzing:analyze",
    ],
    ("test-api-workflows", "api-workflows"): ["test-api-workflows:init", "test-api-workflows:arazzo"],
}
# Shortcuts allowed to chain skills of another plugin.
CROSS_PLUGIN = {("report", "profile")}
# Backticked plugin:skill tokens in the body.
REF = re.compile(r"`/?([a-z0-9-]+):([a-z0-9-]+)`")


def split(plugin, name):
    text = (REPO / plugin / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    _, front, body = text.split("---\n", 2)
    return front, body


class TestShortcutSkills(unittest.TestCase):
    def test_frontmatter_disables_model_invocation(self):
        for (plugin, name), _ in SHORTCUTS.items():
            with self.subTest(shortcut=name):
                front, _ = split(plugin, name)
                self.assertRegex(front, rf"(?m)^name: {re.escape(name)}$")
                self.assertRegex(front, r"(?m)^disable-model-invocation: true$")

    def test_names_only_existing_skills_of_its_chain(self):
        for (plugin, name), chain in SHORTCUTS.items():
            with self.subTest(shortcut=name):
                _, body = split(plugin, name)
                refs = [(p, s) for p, s in REF.findall(body) if (p, s) != (plugin, name)]
                self.assertTrue(refs, "no skill references found")
                for ref_plugin, ref_skill in refs:
                    self.assertIn(f"{ref_plugin}:{ref_skill}", chain)
                    self.assertTrue((REPO / ref_plugin / "skills" / ref_skill / "SKILL.md").is_file())
                    if (plugin, name) not in CROSS_PLUGIN:
                        self.assertEqual(ref_plugin, plugin)

    def test_chain_order_is_pinned(self):
        for (plugin, name), chain in SHORTCUTS.items():
            with self.subTest(shortcut=name):
                _, body = split(plugin, name)
                seen = list(dict.fromkeys(f"{p}:{s}" for p, s in REF.findall(body) if (p, s) != (plugin, name)))
                self.assertEqual(seen, chain)

    def test_only_shortcuts_disable_model_invocation(self):
        found = set()
        for skill in sorted(REPO.glob("*/skills/*/SKILL.md")):
            _, front, _ = skill.read_text(encoding="utf-8").split("---\n", 2)
            if re.search(r"(?m)^disable-model-invocation: true$", front):
                found.add((skill.parts[-4], skill.parts[-2]))
        self.assertEqual(found, set(SHORTCUTS))

    def test_project_profile_hands_topology_the_stack_contract(self):
        _, body = split("discover", "project-profile")
        self.assertIn("`discover:topology` with `[path]` and the stack contract", " ".join(body.split()))

    def test_report_profile_hands_topology_and_access_matrix_their_contracts(self):
        _, body = split("report", "profile")
        flat = " ".join(body.split())
        self.assertIn("`discover:topology` with `[path]` and the stack contract", flat)
        self.assertIn("`discover:access-matrix` with `[path]` and the stack, docs, personas and journeys", flat)

    def test_project_profile_hands_access_matrix_all_four_contracts(self):
        _, body = split("discover", "project-profile")
        flat = " ".join(body.split())
        self.assertIn("`discover:access-matrix` with `[path]` and the stack, docs, personas and journeys", flat)
        _, matrix = split("discover", "access-matrix")
        self.assertIn("invoke only the inputs you were not handed", " ".join(matrix.split()))


if __name__ == "__main__":
    unittest.main()

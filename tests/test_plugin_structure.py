# tests/test_plugin_structure.py
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[1]
MARKETPLACE = REPO / ".claude-plugin" / "marketplace.json"
PLUGIN_ROOT_REF = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}(/[A-Za-z0-9_./-]+)")
BUNDLED_PATH = re.compile(r"(?<![A-Za-z0-9_./${}-])((?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]+)")

# Bundled paths a SKILL.md may name without the plugin root, keyed by (skill file, path).
# The rule sees only a path with a directory part and a file extension (BUNDLED_PATH) that
# exists as a file under the plugin root; bare file names, directories and skill-relative
# reads are outside it. Each listed key is a passing prose mention, not a path the agent
# resolves at runtime; the value is (count, reason). Any other such path must be written
# ${CLAUDE_PLUGIN_ROOT}/<path> (#167).
PASSING_MENTIONS = {
    ("environment/skills/check/SKILL.md", "scripts/env_check.py"): (
        2,
        "prose naming the script the skill's runner wraps",
    ),
    ("issues/skills/backlog/SKILL.md", "scripts/gh-issues.py"): (1, "prose naming the helper script"),
    ("localization/skills/analyze/SKILL.md", "scripts/check-i18n.py"): (3, "prose naming the checker"),
    ("localization/skills/backfill/SKILL.md", "scripts/find_duplicate_localizations.py"): (
        1,
        "prose naming the helper",
    ),
    ("localization/skills/backfill/SKILL.md", "scripts/check-i18n.py"): (2, "prose naming the checker"),
    ("localization/skills/coverage/SKILL.md", "scripts/check-i18n.py"): (3, "prose naming the checker"),
    ("session/skills/go/SKILL.md", "scripts/repo-state.sh"): (1, "prose naming the helper"),
    ("session/skills/handoff/SKILL.md", "scripts/repo-state.sh"): (1, "prose naming the helper"),
}

# Listed keys whose file never names the path with the plugin root (the rest each have a prefixed twin).
NO_PREFIXED_TWIN = {("localization/skills/backfill/SKILL.md", "scripts/check-i18n.py")}


def unprefixed_bundled_paths(plugin, text):
    """Count each mention of a file under ``plugin`` written without ${CLAUDE_PLUGIN_ROOT}/."""
    found = {}
    for match in BUNDLED_PATH.finditer(text):
        path = match.group(1)
        if (plugin / path).is_file():
            found[path] = found.get(path, 0) + 1
    return found


def unlisted_or_miscounted(found, listed):
    """Messages for each (skill, path) whose count of unprefixed mentions differs from the listed count."""
    expected = {key: count for key, (count, _reason) in listed.items()}
    messages = [
        f"{key[0]}: {count} mention(s) of {key[1]} without ${{CLAUDE_PLUGIN_ROOT}}/ (listed: {expected.get(key, 0)})"
        for key, count in sorted(found.items())
        if expected.get(key, 0) != count
    ]
    messages += [
        f"{key[0]}: listed passing mention of {key[1]} is gone; drop it from PASSING_MENTIONS"
        for key in sorted(set(expected) - set(found))
    ]
    return messages


def plugin_dirs():
    # parents[1], not parent: the match is <plugin>/.claude-plugin/plugin.json,
    # so one level up is .claude-plugin and two levels up is the plugin dir.
    return sorted(p.parents[1] for p in REPO.glob("*/.claude-plugin/plugin.json"))


def skill_files():
    return sorted(REPO.glob("*/skills/*/SKILL.md"))


def hook_files():
    return sorted(REPO.glob("*/hooks/hooks.json"))


class TestPluginStructure(unittest.TestCase):
    def test_every_plugin_is_registered_in_the_marketplace(self):
        registered = {
            entry["source"].lstrip("./") for entry in json.loads(MARKETPLACE.read_text(encoding="utf-8"))["plugins"]
        }
        for plugin in plugin_dirs():
            with self.subTest(plugin=plugin.name):
                self.assertIn(plugin.name, registered)

    def test_every_plugin_manifest_has_name_and_description(self):
        for plugin in plugin_dirs():
            with self.subTest(plugin=plugin.name):
                data = json.loads((plugin / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
                self.assertEqual(data["name"], plugin.name)
                self.assertTrue(data["description"].strip())

    def test_every_skill_has_name_and_description_frontmatter(self):
        for skill in skill_files():
            with self.subTest(skill=str(skill.relative_to(REPO))):
                text = skill.read_text(encoding="utf-8")
                self.assertTrue(text.startswith("---\n"), "missing frontmatter")
                front = text.split("---", 2)[1]
                self.assertRegex(front, r"(?m)^name:\s*\S+")
                self.assertRegex(front, r"(?m)^description:\s*\S+")

    def test_every_skill_frontmatter_is_strict_yaml(self):
        for skill in skill_files():
            with self.subTest(skill=str(skill.relative_to(REPO))):
                front = skill.read_text(encoding="utf-8").split("---", 2)[1]
                data = yaml.safe_load(front)
                self.assertIsInstance(data["description"], str)
                self.assertTrue(data["description"].strip())

    def test_skill_frontmatter_name_matches_directory(self):
        for skill in skill_files():
            with self.subTest(skill=str(skill.relative_to(REPO))):
                front = skill.read_text(encoding="utf-8").split("---", 2)[1]
                name = re.search(r"(?m)^name:\s*(\S+)", front).group(1)
                self.assertEqual(name, skill.parent.name)

    def test_skill_frontmatter_has_no_version_field(self):
        # Skill-level versions have no consumer (harnesses and install caching
        # key on plugin.json's version) and drift silently; the plugin version
        # is the only one.
        for skill in skill_files():
            front = skill.read_text(encoding="utf-8").split("---", 2)[1]
            with self.subTest(skill=str(skill.relative_to(REPO))):
                self.assertNotRegex(front, r"(?m)^version:")

    def test_plugin_root_references_resolve(self):
        for skill in skill_files():
            plugin = skill.parents[2]
            for ref in PLUGIN_ROOT_REF.findall(skill.read_text(encoding="utf-8")):
                with self.subTest(skill=skill.parent.name, ref=ref):
                    self.assertTrue((plugin / ref.lstrip("/")).exists(), f"{skill} references missing {ref}")

    def test_hooks_json_parses(self):
        for hooks_file in hook_files():
            with self.subTest(hooks=str(hooks_file.relative_to(REPO))):
                json.loads(hooks_file.read_text(encoding="utf-8"))

    def test_hooks_json_plugin_root_references_resolve(self):
        for hooks_file in hook_files():
            plugin = hooks_file.parents[1]
            for ref in PLUGIN_ROOT_REF.findall(hooks_file.read_text(encoding="utf-8")):
                with self.subTest(hooks=plugin.name, ref=ref):
                    self.assertTrue((plugin / ref.lstrip("/")).exists(), f"{hooks_file} references missing {ref}")

    def test_a_bundled_path_carries_the_plugin_root_or_is_a_listed_passing_mention(self):
        found = {}
        for skill in skill_files():
            rel = str(skill.relative_to(REPO))
            for path, count in unprefixed_bundled_paths(skill.parents[2], skill.read_text(encoding="utf-8")).items():
                found[(rel, path)] = count
        self.assertEqual([], unlisted_or_miscounted(found, PASSING_MENTIONS))

    def test_a_listed_passing_mention_has_its_prefixed_twin_in_the_same_file(self):
        for (rel, path), _value in sorted(PASSING_MENTIONS.items()):
            text = (REPO / rel).read_text(encoding="utf-8")
            twin = "${CLAUDE_PLUGIN_ROOT}/" + path
            with self.subTest(skill=rel, path=path):
                if (rel, path) in NO_PREFIXED_TWIN:
                    self.assertNotIn(twin, text, "now has a twin; drop it from NO_PREFIXED_TWIN")
                else:
                    self.assertIn(twin, text, "a passing mention needs the prefixed form named once in the file")

    def test_the_plugin_root_rule_flags_planted_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugin = Path(tmp)
            (plugin / "scripts").mkdir()
            (plugin / "scripts" / "tool.py").write_text("", encoding="utf-8")
            self.assertEqual(unprefixed_bundled_paths(plugin, "run scripts/tool.py now"), {"scripts/tool.py": 1})
            self.assertEqual(unprefixed_bundled_paths(plugin, "run ${CLAUDE_PLUGIN_ROOT}/scripts/tool.py now"), {})
            self.assertEqual(unprefixed_bundled_paths(plugin, "run scripts/other.py now"), {})
            found = {("planted/SKILL.md", "scripts/tool.py"): 1}
            # an unlisted passing mention fails; a listed one with the right count passes; a stale listing fails
            self.assertEqual(len(unlisted_or_miscounted(found, {})), 1)
            self.assertEqual(unlisted_or_miscounted(found, {("planted/SKILL.md", "scripts/tool.py"): (1, "x")}), [])
            self.assertEqual(len(unlisted_or_miscounted({}, {("planted/SKILL.md", "scripts/tool.py"): (1, "x")})), 1)


MD_LINK = re.compile(r"\[[^\]]*\]\((?!https?://|#|mailto:)([^)#]+?)(?:#[^)]*)?\)")
SUBAGENT_REF = re.compile(r"\bsub-?agents?\b", re.IGNORECASE)
FALLBACK_MARKER = "**No-subagent fallback:**"


class TestCodexParity(unittest.TestCase):
    def test_relative_markdown_links_resolve(self):
        for skill in skill_files():
            text = skill.read_text(encoding="utf-8")
            for target in MD_LINK.findall(text):
                if "${" in target:
                    continue  # env-var paths are covered by test_plugin_root_references_resolve
                with self.subTest(skill=str(skill.relative_to(REPO)), link=target):
                    self.assertTrue((skill.parent / target).exists(), f"dangling relative link: {target}")

    def test_dispatching_skills_declare_no_subagent_fallback(self):
        for skill in skill_files():
            text = skill.read_text(encoding="utf-8")
            if not SUBAGENT_REF.search(text):
                continue
            with self.subTest(skill=str(skill.relative_to(REPO))):
                self.assertIn(FALLBACK_MARKER, text, "skill dispatches subagents but has no fallback note")


if __name__ == "__main__":
    unittest.main()

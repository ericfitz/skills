import json
import re
from pathlib import Path
import unittest

from bumplib import contracts as c


class TestContracts(unittest.TestCase):
    def test_update_record_defaults(self):
        r = c.UpdateRecord(
            name="eslint",
            current="9.38.0",
            latest="9.39.2",
            wanted="9.39.2",
            bump=c.BUMP_MINOR,
            kind="direct",
            location="package.json",
        )
        self.assertFalse(r.pinned)
        self.assertEqual(r.meta, {})
        self.assertEqual(r.ecosystem, "")

    def test_advisory_meta_defaults_to_empty(self):
        adv = c.Advisory(package="p", ecosystem="go", severity="", current="", fixed="")
        self.assertEqual(adv.meta, {})

    def test_advisory_meta_round_trips(self):
        adv = c.Advisory(package="p", ecosystem="go", severity="", current="", fixed="", meta={"level": "symbol"})
        self.assertEqual(c.load_advisories(c.dump([adv]))[0].meta, {"level": "symbol"})

    def test_an_advisory_payload_without_meta_loads(self):
        payload = [{"package": "p", "ecosystem": "go", "severity": "", "current": "", "fixed": ""}]
        self.assertEqual(c.load_advisories(payload)[0].meta, {})

    def test_dump_is_stable_json(self):
        r = c.UpdateRecord(
            name="a",
            current="1.0.0",
            latest="1.0.1",
            wanted="1.0.1",
            bump=c.BUMP_PATCH,
            kind="direct",
            location="go.mod",
        )
        parsed = json.loads(c.dump(r))
        self.assertEqual(parsed["name"], "a")
        self.assertEqual(parsed["bump"], "patch")
        self.assertEqual(parsed["pinned"], False)

    def test_dump_list_roundtrips_records(self):
        recs = [
            c.UpdateRecord(
                name="a",
                current="1.0.0",
                latest="2.0.0",
                wanted="1.0.0",
                bump=c.BUMP_MAJOR,
                kind="direct",
                location="go.mod",
            )
        ]
        back = c.load_records(c.dump(recs))
        self.assertEqual(back[0].name, "a")
        self.assertEqual(back[0].bump, "major")

    def test_load_advisories(self):
        s = c.dump(
            [
                c.Advisory(
                    package="qs",
                    ecosystem="node",
                    severity="HIGH",
                    current="6.14.1",
                    fixed="6.14.2",
                    ids=["CVE-1"],
                    source="audit",
                )
            ]
        )
        adv = c.load_advisories(s)
        self.assertEqual(adv[0].ids, ["CVE-1"])


class TestApplyProse(unittest.TestCase):
    """The bump documents state `notApplied` as every adapter's contract (#162)."""

    ROOT = Path(__file__).resolve().parent.parent / "dependencies" / "skills" / "bump"

    def apply_row(self):
        text = (self.ROOT / "reference" / "contracts.md").read_text()
        return next(line for line in text.splitlines() if line.startswith("| `apply` |"))

    def test_contracts_apply_row_covers_every_ecosystem(self):
        row = self.apply_row()
        for needle in (
            "notApplied",
            "`replaced`",
            "go list -mod=readonly -m -e -json",
            "--upgrade-package",
            "already locked",
            "lands in neither list",
            "(pnpm `from`, npm `resolved`)",
            "after the last step: `go mod tidy`, then `go work sync` in a workspace, then for a vendored module `go mod vendor`",
            "uv reads `uv.lock` before and after; pip reads `pip list --format json` after the install",
            "(landed or exceeded; Node uses the release line",
            "-r update",
            "two causes: a later spec in the same batch pulling the module down, or `go mod tidy` dropping",
            "Go non-semver query such as `m@latest`",
            "`--upgrade-package name` for each target",
        ):
            self.assertIn(needle, row, needle)
        self.assertNotIn('adds `"notApplied"`', row)

    def test_skill_notapplied_is_not_node_only(self):
        text = (self.ROOT / "SKILL.md").read_text()
        self.assertNotIn("If a Node result carries", text)
        self.assertNotIn('Node adds "notApplied"', text)
        self.assertIn("every ecosystem", text)
        self.assertIn("**If a result carries a non-empty `notApplied`**", text)
        self.assertIn("`replaced`", text)
        self.assertNotIn("except a Go", text)
        self.assertIn("two causes. (1) A later spec in the same batch pulled the module down", text)
        self.assertIn("(2) `go mod tidy` dropped the requirement because nothing imports the module", text)
        self.assertNotIn("only possible when the batch held other specs", text)

    def test_adding_adapters_names_every_adapter(self):
        text = (self.ROOT / "reference" / "adding-adapters.md").read_text()
        self.assertNotIn("(Node does this from `ls --json`)", text)
        self.assertIn("Node, Go and Python", text)


class TestAdvisoryProse(unittest.TestCase):
    """The bump documents state advisory `meta`, audit failures and paginated alerts (#166)."""

    ROOT = Path(__file__).resolve().parent.parent / "dependencies" / "skills" / "bump"

    def text(self, *parts):
        return (self.ROOT.joinpath(*parts)).read_text()

    def row(self, prefix, section="### Advisory"):
        lines = self.text("reference", "contracts.md").splitlines()
        start = lines.index(section) if section in lines else 0
        return next(line for line in lines[start:] if line.startswith(prefix))

    def test_contracts_advisory_table_has_meta_row(self):
        row = self.row("| `meta` |")
        for needle in ("needsPlan", "fixNote", "level", "fixVia"):
            self.assertIn(needle, row)

    def test_contracts_audit_row_states_findings_and_failure(self):
        row = self.row("| `audit` |")
        for needle in ("finding", "level", "exits 1"):
            self.assertIn(needle, row)

    def test_contracts_alerts_row_reads_every_open_alert(self):
        self.assertIn("every open alert", self.row("| `alerts` |"))

    def test_docs_describe_how_categorize_places_no_fix_and_replaced_advisories(self):
        skill = self.text("SKILL.md")
        contracts = self.text("reference", "contracts.md")
        self.assertNotIn("never updated or reported", skill)
        self.assertEqual(skill.count("reported in Needs Plan as a replaced module"), 3)
        for needle in (
            "an advisory with no fixed version beside an update leaves the update a plain update",
            "a package can appear twice",
            "apart from one another (three ways)",
            "two versions of one release by their pre-release",
            "only an advisory's current and fix of one release is kept as `cannot order`",
        ):
            self.assertIn(needle, skill, needle)
        row = self.row("| `meta` |")
        self.assertIn("merge apart", row)
        self.assertIn("only where `fixed` is empty", row)
        self.assertIn("a replaced module is Skipped without its advisory", contracts)

    def test_skill_states_meta_and_audit_failure(self):
        text = self.text("SKILL.md")
        for needle in (
            "advisory.meta.level",
            "advisory.meta.fixVia",
            "cannot order",
            "Go toolchain advisory",
            "Go audit failed",
            "advisories unknown",
            "Node audit",
            "Python audit",
            "Dependabot alerts",
        ):
            self.assertIn(needle, text)
        self.assertNotIn("**Audit/alerts fail**: adapters return empty", text)

    def test_adding_adapters_uses_paginated_alerts(self):
        text = self.text("reference", "adding-adapters.md")
        self.assertIn("--paginate", text)
        self.assertIn("state=open", text)
        self.assertNotIn('"repos/{owner}/{repo}/dependabot/alerts"]', text)

    def test_skill_no_failure_reads_as_empty(self):
        text = self.text("SKILL.md")
        self.assertNotIn("some failures still return empty", text)
        self.assertNotIn("empty is not proof", text)
        for needle in (
            "an `npm audit` or `pnpm audit` that printed nothing or an error object",
            "a failed `uv export`",
            "unusable `pip-audit` output on either path",
            "a failed `gh api`",
            "a failed `gh pr list`",
            "a tool that ran and failed is an error, never empty",
            "yields the empty contract shape (`[]`, empty `Context`",
        ):
            self.assertIn(needle, text)
        bullet = next(line for line in text.splitlines() if line.startswith("- **A `warning: ` line"))
        self.assertIn("warning: ", bullet)
        self.assertIn("final report", bullet)

    def test_contracts_say_a_failed_tool_is_an_error(self):
        text = self.text("reference", "contracts.md")
        self.assertNotIn("audits as `[]`", text)
        self.assertNotIn("Returns `[]` if tool (gh) not installed or `gh api` exits non-zero", text)
        self.assertIn("a non-zero `gh api` exit is an error", text)
        self.assertIn("a non-zero `gh pr list` exit is an error", text)
        self.assertIn("a non-zero `gh issue list` exit is an error", text)
        self.assertIn("`warning: gh not found; ", text)

    def test_adding_adapters_has_no_stale_known_gaps(self):
        text = self.text("reference", "adding-adapters.md")
        self.assertNotIn("known gaps", text)
        self.assertNotIn("python.py:312-313", text)
        self.assertIn("warn(", text)

    def test_docs_match_the_audit_and_gather_behavior(self):
        skill = self.text("SKILL.md")
        contracts = self.text("reference", "contracts.md")
        adding = self.text("reference", "adding-adapters.md")
        for needle in (
            "For `audit`, `alerts`, `prs` and `issues`, adapters **degrade gracefully**",
            "`<what>` is `go audit`, `node audit`, `python audit`, `alerts`, `prs` or `issues`",
            "`outdated` also returns `[]` when its tool is missing or fails, and prints a `warning: ` line",
            "`<source> skipped: <tool> not installed; advisories unknown`",
            "`PR context unknown: <error>`",
            "`Issue context unknown: <error>`",
            "Warnings (every `warning: ` line from Phase 4, verbatim",
            "`warning: pip-audit skipped <name>: <reason>`",
        ):
            self.assertIn(needle, skill, needle)
        self.assertNotIn('treat as "nothing found,"', skill)
        self.assertNotIn("`<tool> not found; <verb> skipped`", skill + contracts + adding)
        for needle in (
            "`uv export failed in <project> (exit N): <tail>`",
            "`govulncheck failed with no findings (exit N): <tail>`",
            "an error object beside no vulnerabilities",
            "`warning: pip-audit skipped <name>: <reason>`",
            "`gh api dependabot alerts printed nothing (exit 0)`",
        ):
            self.assertIn(needle, contracts, needle)
        self.assertNotIn("Raise ValueError for actual errors.", contracts)
        self.assertIn("failures.exit_note(result)", adding)
        self.assertIn("failures.mask", adding)

    def test_adding_adapters_examples_do_not_return_empty_on_failure(self):
        text = self.text("reference", "adding-adapters.md")
        self.assertNotIn("if result.returncode != 0:\n            return []", text)
        self.assertIn('warn("gh not found; alerts skipped")', text)
        self.assertIn("never []", text)


class TestUnitScopedReset(unittest.TestCase):
    """Phase 7 resets only the failing unit; Phase 8 guards on filesModified (#165, #163)."""

    ROOT = Path(__file__).resolve().parent.parent / "dependencies" / "skills" / "bump"

    def text(self, *parts):
        return (self.ROOT.joinpath(*parts)).read_text()

    def phase(self, start, end):
        text = self.text("SKILL.md")
        return text[text.index(start) : text.index(end)]

    def test_no_whole_tree_checkout_anywhere(self):
        text = self.text("SKILL.md")
        self.assertIsNone(re.search(r"git checkout -- \.(?=[ `\n]|$)", text))

    def test_phase_7_resets_this_units_files_in_every_case(self):
        p7 = self.phase("### Phase 7", "### Phase 8")
        self.assertGreaterEqual(p7.count("this unit's `filesModified`"), 4)
        for case in ("an `error` field", "If `applied` is empty", "1. Reset", "**revert that spec**"):
            self.assertIn(case, p7, case)
        self.assertIn("A reset never names a path from another unit's `filesModified`", p7)

    def test_phase_7_gives_the_per_entry_reset_recipe(self):
        p7 = self.phase("### Phase 7", "### Phase 8")
        for needle in (
            "git ls-files --error-unmatch -- <entry>",
            "git checkout -- <entry>",
            "git clean -fdq -- <entry>",
            "never pass several entries to one `git checkout`",
        ):
            self.assertIn(needle, p7, needle)
        for gone in ("Phase 7 snapshot", "is skipped by both steps", "left out of the Phase 8 staging"):
            self.assertNotIn(gone, p7, gone)
        self.assertNotIn("was already untracked when Phase 7 began", p7)

    def test_phase_7_preflight_stops_before_any_apply_on_dirty_write_paths(self):
        p7 = self.phase("### Phase 7", "### Phase 8")
        pre = p7[p7.index("**Preflight") : p7.index("**Reset this unit's files.**")]
        for needle in (
            "git status --porcelain --untracked-files=all",
            "modified, staged or untracked",
            "go.work.sum",
            "`vendor/`",
            "manifest and lockfile",
            "stop the run before any apply",
            "commit or stash these first",
            "Unrelated dirty files are allowed",
            "leftovers of a killed run",
        ):
            self.assertIn(needle, pre, needle)

    def test_phase_8_guard_keys_on_files_modified(self):
        p8 = self.phase("### Phase 8", "### Phase 9")
        guard = p8[: p8.index("Otherwise")]
        self.assertIn("`filesModified`", guard)
        self.assertIn("`git diff --cached --quiet -- <paths>`", p8)
        self.assertIn("a unit with an empty `filesModified` is left out of the commit message", p8)
        self.assertIn("One commit per run", p8)

    def test_phase_8_commits_only_the_passing_units_paths(self):
        p8 = self.phase("### Phase 8", "### Phase 9")
        for needle in (
            "git add -- <paths>",
            'git commit -m "<message>" -- <paths>',
            "git diff --cached --quiet -- <paths>",
            "a user's own staged work",
            "One commit per run",
        ):
            self.assertIn(needle, p8, needle)
        for gone in ("git reset -q -- <path>", "Phase 7 snapshot", "already dirty when Phase 7 began"):
            self.assertNotIn(gone, p8, gone)

    def test_error_failure_template_lists_the_changed_files(self):
        text = self.text("reference", "adding-adapters.md")
        self.assertNotIn('"filesModified": [], "error"', text)
        self.assertIn('"filesModified": [<files the failed batch left changed>], "error"', text)

    def test_skill_prose_matches_the_flow(self):
        text = self.text("SKILL.md")
        self.assertNotIn("Phase 2 stashes only in `MODE=pr`", text)
        self.assertNotIn("the user had edited)", text)
        self.assertNotIn("already at their target", text)

    def test_vendor_directory_is_listed_beside_the_lockfiles(self):
        text = self.text("SKILL.md")
        self.assertRegex(text, r"`filesModified`[^\n]*`vendor/`[^\n]*vendored Go module")
        row = next(ln for ln in self.text("reference", "contracts.md").splitlines() if ln.startswith("| `apply`"))
        self.assertIn("an `error` result's `filesModified` lists the files the failed batch left changed", row)
        self.assertIn("Go adds `vendor/`", row)


if __name__ == "__main__":
    unittest.main()

import dataclasses
import unittest

from pathlib import Path

from bumplib import categorize as cat
from bumplib import contracts as c
from bumplib.ecosystems import go

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "bump"


def rec(name, current, latest, **kw):
    bump = cat.classify_bump(current, latest, kw.get("ecosystem", ""))
    return c.UpdateRecord(
        name=name,
        current=current,
        latest=latest,
        wanted=kw.get("wanted", latest),
        bump=bump,
        kind=kw.get("kind", "direct"),
        location=kw.get("location", "manifest"),
        pinned=kw.get("pinned", False),
        ecosystem=kw.get("ecosystem", ""),
    )


class TestSemver(unittest.TestCase):
    def test_parse_strips_leading_v(self):
        self.assertEqual(cat.parse_semver("v1.2.3"), (1, 2, 3))

    def test_parse_trims_prerelease(self):
        self.assertEqual(cat.parse_semver("2.0.0-rc.1"), (2, 0, 0))

    def test_same_release_is_ordered_by_its_pre_release_tail(self):
        pseudo_old = "v0.0.0-20200116001909-b77594299b42"
        pseudo_new = "v0.0.0-20220412211240-33da011f77ad"
        for current, latest, expected in [
            (pseudo_old, pseudo_new, "patch"),
            (pseudo_new, pseudo_old, "none"),
            ("1.2.3-rc.1", "1.2.3", "patch"),
            ("2.0.0rc1", "2.0.0", "patch"),
            ("1.2.3-rc.9", "1.2.3-rc.10", "patch"),
            ("2.0.0rc1", "2.0.0rc2", "patch"),
            ("1.0.0-alpha", "1.0.0-beta", "patch"),
            ("1.0.0.dev1", "1.0.0a1", "patch"),
            ("1.0.0a1", "1.0.0b1", "patch"),
            ("1.0.0b1", "1.0.0rc1", "patch"),
            ("1.2.3", "1.2.3-rc.1", "none"),
            ("1.2.3-rc.1", "1.2.3rc2", "patch"),  # semver and PEP 440 tails share the stage ranks
            ("1.2.3rc2", "1.2.3-rc.1", "none"),
            ("1.2.3-alpha.2", "1.2.3-beta.1", "patch"),
            ("2.0.0", "2.0.0rc1", "none"),
            ("2.0.0rc2", "2.0.0rc1", "none"),
            ("v2.0.0+incompatible", "v2.0.0", "none"),
            ("1.0.0", "1.0.0.post1", "patch"),
            ("1.0.0.post1", "1.0.0", "none"),
            ("1.0.0", "1.0.0-1", "patch"),  # implicit post-release, not a semver pre-release
            ("1.0.0-1", "1.0.0", "none"),
            ("1.0", "1.0.0", "none"),
        ]:
            with self.subTest(current=current, latest=latest):
                self.assertEqual(cat.classify_bump(current, latest, "python"), expected)

    def test_a_semver_dash_number_tail_is_a_pre_release_outside_pypi(self):
        for ecosystem in ("node", "go"):
            with self.subTest(ecosystem=ecosystem):
                self.assertEqual(cat.classify_bump("2.0.0-0", "2.0.0", ecosystem), "patch")
                self.assertEqual(cat.classify_bump("1.0.0", "1.0.0-1", ecosystem), "none")
                out = cat.categorize([], [adv("p", "2.0.0-0", "2.0.0", ecosystem=ecosystem)], [], {}, set())
                [item] = out.securityFixes
                self.assertEqual(item["bump"], "patch")
                self.assertEqual(out.skipped, [])

    def test_classify_bump_rejects_a_non_string_version_naming_it(self):
        for current, latest in [(None, None), ("1.0.0", None), (None, "1.0.0"), (1, "2")]:
            with self.subTest(current=current, latest=latest), self.assertRaisesRegex(ValueError, "version"):
                cat.classify_bump(current, latest)

    def test_a_string_with_no_digits_has_no_pre_release_tail(self):
        self.assertEqual(cat.classify_bump("next", "rc"), "none")
        # Without the guard "rc" reads as a pre-release of "next" (a release), so this is "patch".
        self.assertEqual(cat.classify_bump("rc", "next"), "none")

    def test_a_non_ascii_digit_in_a_tail_does_not_raise(self):
        self.assertEqual(cat.classify_bump("1.0.0-0.1", "1.0.0-\u00b2"), "patch")

    def test_the_newest_of_two_same_release_fixes_wins_whatever_the_order(self):
        old, new = "v0.0.0-20210101000000-aaaaaaaaaaaa", "v0.0.0-20220101000000-bbbbbbbbbbbb"
        for fixes in ((old, new), (new, old)):
            advs = [adv("m", "v0.0.0-20200101000000-cccccccccccc", f, ids=[f"A{i}"]) for i, f in enumerate(fixes)]
            out = cat.categorize([], advs, [], {}, set())
            [item] = out.securityFixes
            self.assertEqual(item["advisory"]["fixed"], new)

    def test_classify(self):
        self.assertEqual(cat.classify_bump("1.2.3", "2.0.0"), "major")
        self.assertEqual(cat.classify_bump("1.2.3", "1.5.0"), "minor")
        self.assertEqual(cat.classify_bump("1.2.3", "1.2.5"), "patch")
        self.assertEqual(cat.classify_bump("1.2.3", "1.2.3"), "none")

    def test_parse_two_component_version(self):
        """Two-component releases are routine on PyPI (packaging 26.2, attrs 25.3).
        These used to miss the three-group regex entirely and parse as (0, 0, 0)."""
        self.assertEqual(cat.parse_semver("26.2"), (26, 2, 0))
        self.assertEqual(cat.parse_semver("v1.2"), (1, 2, 0))

    def test_parse_single_component_version(self):
        self.assertEqual(cat.parse_semver("5"), (5, 0, 0))

    def test_parse_unparseable_still_zero(self):
        self.assertEqual(cat.parse_semver("latest"), (0, 0, 0))
        self.assertEqual(cat.parse_semver(""), (0, 0, 0))

    def test_classify_two_component_versions(self):
        """Regression: every one of these collapsed to (0, 0, 0) and reported 'none',
        which routes a real update to 'Skipped: up to date' and silently drops it."""
        self.assertEqual(cat.classify_bump("26.2", "26.3"), "minor")
        self.assertEqual(cat.classify_bump("1.2", "2.0"), "major")
        self.assertEqual(cat.classify_bump("26.2", "26.2"), "none")

    def test_classify_mixed_component_counts(self):
        """Regression: '1.2' parsed as (0,0,0) while '1.2.1' parsed as (1,2,1), so a
        patch bump was reported as 'major'."""
        self.assertEqual(cat.classify_bump("1.2", "1.2.1"), "patch")
        self.assertEqual(cat.classify_bump("1.2", "1.3.0"), "minor")
        self.assertEqual(cat.classify_bump("1.2.1", "1.2"), "none")  # downgrade

    def test_classify_three_component_behavior_unchanged(self):
        """The widened parser must not move any version that already parsed."""
        self.assertEqual(cat.parse_semver("2.0.0-rc.1"), (2, 0, 0))
        self.assertEqual(cat.parse_semver("1.2.3.post1"), (1, 2, 3))
        self.assertEqual(cat.classify_bump("0.184.0", "0.185.1"), "minor")


class TestGlob(unittest.TestCase):
    def test_exact_and_prefix(self):
        self.assertTrue(cat.glob_match("zone.js", "zone.js"))
        self.assertFalse(cat.glob_match("zone.jsx", "zone.js"))
        self.assertTrue(cat.glob_match("@angular/core", "@angular/*"))
        self.assertTrue(cat.glob_match("@antv/x6-plugin", "@antv/x6*"))
        self.assertFalse(cat.glob_match("@antv/y", "@antv/x6*"))


class TestCategorize(unittest.TestCase):
    def test_safe_minor(self):
        out = cat.categorize([rec("eslint", "9.38.0", "9.39.2")], [], [], {}, set())
        self.assertEqual(len(out.safe), 1)
        self.assertEqual(out.safe[0]["reason"], "minor update")

    def test_security_patch(self):
        adv = [
            c.Advisory(package="qs", ecosystem="node", severity="HIGH", current="6.14.1", fixed="6.14.2", ids=["CVE-1"])
        ]
        out = cat.categorize([rec("qs", "6.14.1", "6.14.2")], adv, [], {}, set())
        self.assertEqual(len(out.securityFixes), 1)

    def test_major_needs_plan(self):
        out = cat.categorize([rec("typescript", "5.8.0", "6.0.0")], [], [], {}, set())
        self.assertEqual(len(out.needsPlan), 1)
        self.assertIn("Major", out.needsPlan[0]["reason"])

    def test_excluded_needs_plan(self):
        out = cat.categorize([rec("@angular/core", "20.2.0", "20.3.0")], [], ["@angular/*"], {}, set())
        self.assertEqual(len(out.needsPlan), 1)
        self.assertIn("Excluded", out.needsPlan[0]["reason"])

    def test_pinned_needs_plan(self):
        out = cat.categorize([rec("requests", "2.28.0", "2.29.0", pinned=True)], [], [], {}, set())
        self.assertEqual(out.needsPlan[0]["reason"], "pinned")

    def test_pinned_with_advisory_goes_to_plan_not_security(self):
        adv = [
            c.Advisory(package="qs", ecosystem="node", severity="HIGH", current="6.14.1", fixed="6.14.2", ids=["CVE-1"])
        ]
        out = cat.categorize([rec("qs", "6.14.1", "6.14.2", pinned=True)], adv, [], {}, set())
        self.assertEqual(len(out.securityFixes), 0)
        self.assertEqual(len(out.needsPlan), 1)
        self.assertEqual(out.needsPlan[0]["reason"], "pinned")

    def test_hold_needs_plan(self):
        out = cat.categorize([rec("@antv/x6", "2.19.2", "2.20.0")], [], [], {"@antv/x6": "v3 breaking"}, set())
        self.assertIn("Hold", out.needsPlan[0]["reason"])

    def test_replace_target_skipped(self):
        out = cat.categorize([rec("local/mod", "1.0.0", "1.1.0")], [], [], {}, {(".", "local/mod")})
        self.assertEqual(len(out.skipped), 1)

    def test_uptodate_skipped(self):
        out = cat.categorize([rec("a", "1.0.0", "1.0.0")], [], [], {}, set())
        self.assertEqual(len(out.skipped), 1)

    def test_major_security_goes_to_plan(self):
        adv = [
            c.Advisory(package="pgx", ecosystem="go", severity="HIGH", current="4.18.3", fixed="5.0.0", ids=["CVE-9"])
        ]
        out = cat.categorize([rec("pgx", "4.18.3", "5.8.0")], adv, [], {}, set())
        self.assertEqual(len(out.needsPlan), 1)
        self.assertIn("Major security", out.needsPlan[0]["reason"])


def adv(package, current="", fixed="", ids=(), location="", ecosystem="python", severity="HIGH", meta=None):
    return c.Advisory(
        package=package,
        ecosystem=ecosystem,
        severity=severity,
        current=current,
        fixed=fixed,
        ids=list(ids),
        location=location,
        meta=dict(meta or {}),
    )


class TestAdvisoryWithoutUpdateRecord(unittest.TestCase):
    """An advisory on a package that is not directly outdated -- every transitive
    one -- used to vanish because categorize only looked advisories up from an
    update record. Each now lands in exactly one bucket."""

    def _two_sys_advisories(self):
        gin = go.parse_vuln((FIXTURES / "govulncheck_findings_gin.json").read_text())
        first, second = [a for a in gin if a.package == "golang.org/x/sys"]
        self.assertEqual((first.ids, second.ids), (["GO-2022-0493"], ["GO-2026-5024"]))
        return [dataclasses.replace(first, fixed="", meta=dict(first.meta)), second]

    def _django_pair(self):
        note = "pip-audit lists no fix at or above 4.1.0; highest listed fix 3.2.16"
        return [
            adv("django", "4.1.0", "", ids=["PYSEC-1"], location="uv.lock", meta={"fixNote": note}),
            adv("django", "", "3.2.16", ids=["GHSA-d"], location="uv.lock", ecosystem="python"),
        ]

    def test_a_fixed_advisory_never_keeps_a_fix_note(self):
        note = {"fixNote": "stale"}
        for advs in (
            [adv("p", "1.0.0", "1.0.1", ids=["A"], meta=note)],
            [adv("p", "1.0.0", "1.0.1", ids=["A"], meta=note), adv("p", "1.0.0", "1.0.2", ids=["B"], meta=note)],
        ):
            out = cat.categorize([rec("p", "1.0.0", "1.0.2")], advs, [], {}, set())
            [fix] = out.securityFixes
            self.assertNotIn("fixNote", fix["advisory"]["meta"])

    def test_a_needs_plan_advisory_does_not_hide_a_plain_fix(self):
        plan = adv("p", "1.0.0", "1.0.1", ids=["A"], meta={"needsPlan": "toolchain"})
        plain = adv("p", "1.0.0", "1.0.2", ids=["B"])
        for advs in ([plan, plain], [plain, plan]):
            out = cat.categorize([rec("p", "1.0.0", "1.0.2")], advs, [], {}, set())
            [fix] = out.securityFixes
            self.assertEqual(fix["advisory"]["ids"], ["B"])
            [item] = out.needsPlan
            self.assertEqual(item["advisory"]["ids"], ["A"])
            self.assertTrue(item["reason"].startswith("toolchain"))

    def test_a_no_fix_advisory_is_not_hidden_by_a_needs_plan_advisory_with_a_fix(self):
        stdlib = go.parse_vuln((FIXTURES / "govulncheck_findings_stdlib.json").read_text())
        first, second = [a for a in stdlib if a.package == "stdlib"][:2]
        self.assertTrue(first.fixed and second.fixed)
        advs = [dataclasses.replace(first, fixed="", meta=dict(first.meta)), second]
        for ordered in (advs, advs[::-1]):
            out = cat.categorize([], ordered, [], {}, set())
            self.assertEqual(len(out.needsPlan), 2)
            by_ids = {tuple(i["advisory"]["ids"]): i for i in out.needsPlan}
            self.assertEqual(set(by_ids), {tuple(first.ids), tuple(second.ids)})
            self.assertEqual(by_ids[tuple(first.ids)]["advisory"]["fixed"], "")
            self.assertTrue(by_ids[tuple(first.ids)]["reason"].endswith("-> no fixed version)"))
            self.assertEqual(by_ids[tuple(second.ids)]["advisory"]["fixed"], second.fixed)

    def test_the_plan_only_sibling_borrows_the_records_current_when_the_record_consumes_a_fix(self):
        fixed = adv("p", "", "1.0.2", ids=["A"])
        unfixed = adv("p", "", "", ids=["B"])
        for advs in ([fixed, unfixed], [unfixed, fixed]):
            out = cat.categorize([rec("p", "1.0.0", "1.0.2")], advs, [], {}, set())
            [fix] = out.securityFixes
            self.assertEqual(fix["advisory"]["ids"], ["A"])
            [plan] = out.needsPlan
            self.assertEqual(plan["advisory"]["ids"], ["B"])
            self.assertEqual(plan["current"], "1.0.0")
            self.assertNotEqual(plan["bump"], "unknown")

    def test_two_ids_on_one_module_one_unfixed(self):
        out = cat.categorize([], self._two_sys_advisories(), [], {}, set())
        [fix] = out.securityFixes
        self.assertIn("GO-2026-5024", fix["reason"])
        self.assertNotIn("GO-2022-0493", fix["reason"])
        self.assertEqual(fix["advisory"]["ids"], ["GO-2026-5024"])
        [plan] = out.needsPlan
        self.assertEqual(plan["reason"], "security advisory with no fixed version")
        self.assertEqual(plan["advisory"]["ids"], ["GO-2022-0493"])

    def test_a_record_consumes_only_the_advisory_with_a_fix(self):
        r = rec("golang.org/x/sys", "v0.0.0-20200116001909-b77594299b42", "v0.44.0")
        out = cat.categorize([r], self._two_sys_advisories(), [], {}, set())
        [fix] = out.securityFixes
        self.assertEqual(fix["advisory"]["ids"], ["GO-2026-5024"])
        [plan] = out.needsPlan
        self.assertEqual(plan["advisory"]["ids"], ["GO-2022-0493"])

    def test_a_no_fix_advisory_is_not_skipped_behind_a_lower_patch(self):
        out = cat.categorize([], self._django_pair(), [], {}, set())
        [plan] = out.needsPlan
        self.assertEqual(plan["reason"], self._django_pair()[0].meta["fixNote"])
        self.assertEqual(plan["advisory"]["ids"], ["PYSEC-1"])
        [skip] = out.skipped
        self.assertEqual(skip["reason"], "advisory already fixed (4.1.0 >= 3.2.16)")
        self.assertEqual(skip["advisory"]["ids"], ["GHSA-d"])

    def test_a_fix_note_never_travels_with_a_fix(self):
        for advs in (self._two_sys_advisories(), self._django_pair()):
            advs[0].meta["fixNote"] = "n"
            out = cat.categorize([], advs, [], {}, set())
            items = out.safe + out.securityFixes + out.needsPlan + out.skipped
            self.assertEqual(len(items), 2)
            for item in items:
                a = item["advisory"]
                self.assertFalse(a["fixed"] and "fixNote" in a["meta"], item)

    def test_patch_fix_becomes_a_transitive_security_fix(self):
        out = cat.categorize([], [adv("urllib3", "2.7.0", "2.7.1", ids=["GHSA-1"])], [], {}, set())
        [item] = out.securityFixes
        self.assertEqual(
            (item["name"], item["current"], item["latest"], item["bump"], item["kind"]),
            ("urllib3", "2.7.0", "2.7.1", "patch", "transitive"),
        )
        self.assertEqual(item["ecosystem"], "python")
        self.assertIn("GHSA-1", item["reason"])
        self.assertEqual(item["advisory"]["package"], "urllib3")

    def test_several_advisories_merge_to_the_highest_fix(self):
        out = cat.categorize(
            [],
            [
                adv("nltk", "3.10.0", "3.10.1", ids=["A"]),
                adv("nltk", "", "3.10.3", ids=["B"], location="uv.lock"),
                adv("nltk", "3.10.0", "3.10.2", ids=["A", "C"]),
            ],
            [],
            {},
            set(),
        )
        [item] = out.securityFixes
        self.assertEqual((item["current"], item["latest"], item["bump"]), ("3.10.0", "3.10.3", "patch"))
        self.assertEqual(item["advisory"]["ids"], ["A", "B", "C"])
        self.assertEqual(out.needsPlan, [])

    def test_highest_severity_wins_the_merge(self):
        out = cat.categorize(
            [],
            [
                adv("a", "1.0.0", "1.0.1", severity="LOW"),
                adv("a", "1.0.0", "1.0.1", severity="CRITICAL"),
                adv("a", "1.0.0", "1.0.1", severity=""),
            ],
            [],
            {},
            set(),
        )
        self.assertEqual(out.securityFixes[0]["advisory"]["severity"], "CRITICAL")

    def test_major_fix_needs_a_plan(self):
        out = cat.categorize([], [adv("pkg", "1.4.0", "2.0.0")], [], {}, set())
        [item] = out.needsPlan
        self.assertIn("Major security fix", item["reason"])
        self.assertEqual(item["kind"], "transitive")

    def test_excluded_transitive_needs_a_plan(self):
        out = cat.categorize([], [adv("pkg", "1.4.0", "1.4.1")], ["pkg"], {}, set())
        self.assertEqual(out.needsPlan[0]["reason"], "Excluded (pkg)")
        self.assertEqual(out.securityFixes, [])

    def test_held_transitive_needs_a_plan(self):
        out = cat.categorize([], [adv("pkg", "1.4.0", "1.4.1")], [], {"pkg": "why"}, set())
        self.assertEqual(out.needsPlan[0]["reason"], "Hold: why")

    def test_unknown_current_version_needs_a_plan(self):
        """Dependabot does not report the installed version, so the bump cannot
        be classified; it is surfaced, not guessed."""
        out = cat.categorize([], [adv("qs", "", "6.14.2", ecosystem="node")], [], {}, set())
        [item] = out.needsPlan
        self.assertEqual((item["bump"], item["latest"]), ("unknown", "6.14.2"))
        self.assertIn("current version unknown", item["reason"])

    def test_no_fixed_version_needs_a_plan(self):
        out = cat.categorize([], [adv("nltk", "3.10.3", "")], [], {}, set())
        [item] = out.needsPlan
        self.assertIn("no fixed version", item["reason"])

    def test_already_at_the_fix_is_skipped(self):
        out = cat.categorize([], [adv("a", "2.0.0", "1.9.0")], [], {}, set())
        self.assertEqual(out.skipped[0]["reason"], "advisory already fixed (2.0.0 >= 1.9.0)")

    def test_nested_project_advisory_needs_a_plan_naming_the_location(self):
        out = cat.categorize([], [adv("pypdf", "", "6.19.0", location="writing/skills/boring/uv.lock")], [], {}, set())
        [item] = out.needsPlan
        self.assertEqual(item["location"], "writing/skills/boring/uv.lock")
        self.assertIn("writing/skills/boring/uv.lock", item["reason"])

    def test_nested_and_root_advisories_on_one_package_stay_separate(self):
        out = cat.categorize(
            [],
            [
                adv("nltk", "3.10.0", "3.10.3", location="uv.lock"),
                adv("nltk", "", "3.10.3", location="writing/skills/boring/uv.lock"),
            ],
            [],
            {},
            set(),
        )
        self.assertEqual([i["location"] for i in out.securityFixes], ["uv.lock"])
        self.assertEqual([i["location"] for i in out.needsPlan], ["writing/skills/boring/uv.lock"])

    def test_nested_advisory_does_not_mark_a_root_update_as_a_security_fix(self):
        out = cat.categorize(
            [rec("pypdf", "6.20.0", "6.21.0")], [adv("pypdf", "", "6.19.0", location="sub/uv.lock")], [], {}, set()
        )
        self.assertEqual([i["name"] for i in out.safe], ["pypdf"])
        self.assertEqual([i["location"] for i in out.needsPlan], ["sub/uv.lock"])

    def test_advisory_matching_an_update_record_is_not_duplicated(self):
        out = cat.categorize(
            [rec("qs", "6.14.1", "6.14.2")], [adv("qs", "6.14.1", "6.14.2", ecosystem="node")], [], {}, set()
        )
        self.assertEqual(len(out.securityFixes), 1)
        self.assertEqual(out.needsPlan, [])
        self.assertEqual(out.securityFixes[0]["kind"], "direct")

    def test_output_order_is_deterministic(self):
        advs = [adv("b", "1.0.0", "1.0.1"), adv("a", "1.0.0", "1.0.1")]
        first = cat.categorize([], advs, [], {}, set())
        second = cat.categorize([], list(reversed(advs)), [], {}, set())
        self.assertEqual([i["name"] for i in first.securityFixes], ["a", "b"])
        self.assertEqual(first, second)


NESTED = "writing/skills/boring"
TWO_PROJECTS = [{"dir": ".", "members": ["."]}, {"dir": NESTED, "members": [NESTED]}]


class TestProjects(unittest.TestCase):
    """Matching is per (project, package); every item carries its `project`."""

    def test_two_projects_locking_one_package_at_different_versions(self):
        """Each project's advisory matches only its own record: the root's nltk 3.10.0
        needs the fix, the nested nltk 3.10.3 is already past it."""
        updates = [
            rec("nltk", "3.10.0", "3.10.4", location="uv.lock"),
            rec("nltk", "3.10.3", "3.10.4", location=f"{NESTED}/uv.lock"),
        ]
        advs = [
            adv("nltk", "3.10.0", "3.10.3", ids=["GHSA-r"], location="uv.lock"),
            adv("nltk", "3.10.2", "3.10.3", ids=["GHSA-n"], location=f"{NESTED}/uv.lock"),
        ]
        out = cat.categorize(updates, advs, [], {}, set(), TWO_PROJECTS)
        by_project = {i["project"]: i for i in out.securityFixes}
        self.assertEqual(set(by_project), {".", NESTED})
        self.assertEqual(by_project["."]["advisory"]["ids"], ["GHSA-r"])
        self.assertEqual(by_project["."]["current"], "3.10.0")
        self.assertEqual(by_project[NESTED]["advisory"]["ids"], ["GHSA-n"])
        self.assertEqual(by_project[NESTED]["current"], "3.10.3")
        self.assertEqual(out.safe + out.needsPlan, [])

    def test_advisory_for_one_project_does_not_touch_the_others_record(self):
        updates = [
            rec("pypdf", "6.20.0", "6.21.0", location="uv.lock"),
            rec("pypdf", "6.20.0", "6.21.0", location=f"{NESTED}/uv.lock"),
        ]
        advs = [adv("pypdf", "6.20.0", "6.21.0", location=f"{NESTED}/uv.lock")]
        out = cat.categorize(updates, advs, [], {}, set(), TWO_PROJECTS)
        self.assertEqual([(i["project"], i["name"]) for i in out.securityFixes], [(NESTED, "pypdf")])
        self.assertEqual([(i["project"], i["name"]) for i in out.safe], [(".", "pypdf")])

    def test_covered_nested_advisory_without_a_record_is_a_transitive_fix(self):
        out = cat.categorize(
            [], [adv("pypdf", "6.19.0", "6.21.0", location=f"{NESTED}/uv.lock")], [], {}, set(), TWO_PROJECTS
        )
        [item] = out.securityFixes
        self.assertEqual((item["project"], item["kind"]), (NESTED, "transitive"))

    def test_uncovered_directory_still_needs_a_plan(self):
        out = cat.categorize([], [adv("pypdf", "", "6.19.0", location="other/uv.lock")], [], {}, set(), TWO_PROJECTS)
        [item] = out.needsPlan
        self.assertIn("separate project", item["reason"])
        self.assertEqual(item["project"], "other")

    def test_workspace_members_belong_to_their_project(self):
        node = [{"dir": ".", "members": [".", "packages/viewer"]}]
        out = cat.categorize(
            [rec("qs", "6.14.1", "6.14.2", location="packages/viewer/package.json")],
            [adv("qs", "6.14.1", "6.14.2", ecosystem="node", location="packages/viewer/package.json")],
            [],
            {},
            set(),
            node,
        )
        self.assertEqual([(i["project"], i["name"]) for i in out.securityFixes], [(".", "qs")])

    def test_default_projects_reproduce_the_previous_behavior(self):
        """No `projects`: only the root is covered, a subdirectory manifest is not."""
        out = cat.categorize(
            [rec("qs", "6.14.1", "6.14.2", location="package.json")],
            [adv("qs", "6.14.1", "6.14.2", ecosystem="node"), adv("qs", "", "6.14.2", location="sub/package.json")],
            [],
            {},
            set(),
        )
        self.assertEqual([(i["project"], i["name"]) for i in out.securityFixes], [(".", "qs")])
        [nested] = out.needsPlan
        self.assertIn("separate project", nested["reason"])

    def test_every_item_carries_a_project(self):
        out = cat.categorize(
            [
                rec("a", "1.0.0", "1.0.1", location=f"{NESTED}/uv.lock"),
                rec("b", "1.0.0", "2.0.0"),
                rec("c", "1.0.0", "1.0.0"),
            ],
            [],
            [],
            {},
            set(),
            TWO_PROJECTS,
        )
        items = out.safe + out.needsPlan + out.skipped
        self.assertEqual({i["name"]: i["project"] for i in items}, {"a": NESTED, "b": ".", "c": "."})

    def test_record_outside_every_member_keeps_its_own_directory(self):
        out = cat.categorize(
            [rec("a", "1.0.0", "1.0.1", location="elsewhere/uv.lock")], [], [], {}, set(), TWO_PROJECTS
        )
        self.assertEqual(out.safe[0]["project"], "elsewhere")


class TestRenamed(unittest.TestCase):
    def _renamed(self, name="github.com/google/cel-go", cur="v0.29.2", lat="v0.32.0", last="v0.31.0", **kw):
        r = rec(name, cur, lat, **kw)
        r.meta = {"renamedTo": "cel.dev/cel-go", "lastVersionWithPath": last}
        return r

    def test_renamed_goes_to_needs_plan_with_reason(self):
        out = cat.categorize([self._renamed()], [], [], {}, set())
        self.assertEqual(out.safe, [])
        self.assertEqual(
            out.needsPlan[0]["reason"],
            "Renamed (github.com/google/cel-go -> cel.dev/cel-go at v0.32.0); v0.31.0 is the last version under the old path",
        )

    def test_renamed_without_old_path_version(self):
        out = cat.categorize([self._renamed(last="")], [], [], {}, set())
        self.assertTrue(out.needsPlan[0]["reason"].endswith("; no newer version keeps the old path"))

    def test_renamed_keeps_advisory_and_beats_security_and_major(self):
        adv = [
            c.Advisory(
                package="github.com/google/cel-go",
                ecosystem="go",
                severity="HIGH",
                current="",
                fixed="v0.32.0",
                ids=["GO-1"],
            )
        ]
        out = cat.categorize([self._renamed(cur="v0.1.0")], adv, [], {}, set())
        self.assertEqual(out.securityFixes, [])
        self.assertEqual(out.needsPlan[0]["advisory"]["ids"], ["GO-1"])
        self.assertTrue(out.needsPlan[0]["reason"].startswith("Renamed ("))

    def test_renamed_with_a_no_fix_advisory_is_a_plain_rename(self):
        a = adv("github.com/google/cel-go", "", "", ids=["GO-1"], ecosystem="go")
        out = cat.categorize([self._renamed(cur="v0.1.0")], [a], [], {}, set())
        renamed, no_fix = sorted(out.needsPlan, key=lambda i: i["advisory"] is not None)
        self.assertTrue(renamed["reason"].startswith("Renamed ("))
        self.assertIsNone(renamed["advisory"])
        self.assertEqual(no_fix["reason"], "security advisory with no fixed version")
        self.assertEqual(no_fix["current"], "v0.1.0")

    def test_renamed_replace_target_and_up_to_date_still_skipped(self):
        out = cat.categorize([self._renamed()], [], [], {}, {(".", "github.com/google/cel-go")})
        self.assertEqual(out.skipped[0]["reason"], "replace directive")
        same = self._renamed(cur="v0.32.0")
        out = cat.categorize([same], [], [], {}, set())
        self.assertEqual(out.skipped[0]["reason"], "up to date")


class TestAdvisoryMeta(unittest.TestCase):
    """`meta` notes route an advisory; versions that cannot be ordered are planned."""

    NOTE = "Go toolchain advisory; raise the go or toolchain directive"

    def _no_fix_advisory(self):
        [a] = go.parse_vuln((FIXTURES / "govulncheck_finding_no_fix.json").read_text())
        return a

    def _go_rec(self, name, current, latest):
        r = rec(name, current, latest)
        r.ecosystem = "go"
        return r

    def test_an_update_with_a_no_fix_advisory_is_a_plain_update(self):
        a = self._no_fix_advisory()
        r = self._go_rec("gopkg.in/square/go-jose.v2", "v2.6.0", "v2.6.3")
        self.assertEqual(r.bump, "patch")
        out = cat.categorize([r], [a], [], {}, set())
        self.assertEqual(out.securityFixes, [])
        [safe] = out.safe
        self.assertEqual(safe["reason"], "patch update")
        self.assertIsNone(safe["advisory"])
        [plan] = out.needsPlan
        self.assertEqual(plan["reason"], "security advisory with no fixed version")
        self.assertEqual(plan["advisory"]["ids"], ["GO-2024-2631"])
        self.assertEqual(plan["current"], "v2.6.0")

    def test_a_major_update_with_a_no_fix_advisory_is_a_plain_major(self):
        a = self._no_fix_advisory()
        r = self._go_rec("gopkg.in/square/go-jose.v2", "v2.6.0", "v3.0.0")
        self.assertEqual(r.bump, "major")
        out = cat.categorize([r], [a], [], {}, set())
        self.assertEqual(out.securityFixes, [])
        self.assertEqual(out.safe, [])
        major, no_fix = sorted(out.needsPlan, key=lambda i: i["advisory"] is not None)
        self.assertEqual(major["reason"], "Major (v2.6.0 -> v3.0.0)")
        self.assertIsNone(major["advisory"])
        self.assertEqual(no_fix["reason"], "security advisory with no fixed version")

    def test_a_needs_plan_note_is_read_on_the_record_path(self):
        a = adv("p", "", "1.2.4", meta={"needsPlan": "note"})
        out = cat.categorize([rec("p", "1.2.3", "1.2.4")], [a], [], {}, set())
        self.assertEqual(out.securityFixes, [])
        [safe] = out.safe
        self.assertIsNone(safe["advisory"])
        [plan] = out.needsPlan
        self.assertEqual(plan["reason"], "note (1.2.3 -> 1.2.4)")

    def test_a_fix_note_is_read_on_the_record_path(self):
        a = adv("p", "1.2.3", "", meta={"fixNote": "why"})
        out = cat.categorize([rec("p", "1.2.3", "1.2.4")], [a], [], {}, set())
        self.assertEqual(out.securityFixes, [])
        self.assertEqual(out.needsPlan[0]["reason"], "why")

    def test_an_advisory_with_a_fix_beside_a_patch_record_is_still_a_security_fix(self):
        a = adv("p", "1.2.3", "1.2.4", ids=["GHSA-x"])
        out = cat.categorize([rec("p", "1.2.3", "1.2.4")], [a], [], {}, set())
        [item] = out.securityFixes
        self.assertEqual(item["reason"], "security fix (GHSA-x)")
        self.assertEqual((out.safe, out.needsPlan), ([], []))

    def test_needs_plan_note_routes_a_patch_fix_to_needs_plan(self):
        a = adv("stdlib", "v1.26.4", "v1.26.6", ecosystem="go", meta={"needsPlan": self.NOTE})
        out = cat.categorize([], [a], [], {}, set())
        [item] = out.needsPlan
        self.assertEqual(item["reason"], f"{self.NOTE} (v1.26.4 -> v1.26.6)")
        self.assertEqual(out.securityFixes, [])

    def test_needs_plan_note_names_a_missing_fix_and_a_missing_current(self):
        meta = {"needsPlan": self.NOTE}
        out = cat.categorize([], [adv("stdlib", "v1.26.4", "", ecosystem="go", meta=meta)], [], {}, set())
        self.assertTrue(out.needsPlan[0]["reason"].endswith("(v1.26.4 -> no fixed version)"))
        out = cat.categorize([], [adv("stdlib", "", "v1.26.6", ecosystem="go", meta=meta)], [], {}, set())
        self.assertTrue(out.needsPlan[0]["reason"].endswith("(unknown -> v1.26.6)"))

    def test_an_uncovered_project_still_wins_over_the_note(self):
        a = adv("stdlib", "v1.26.4", "v1.26.6", ecosystem="go", location="other/go.mod", meta={"needsPlan": self.NOTE})
        out = cat.categorize([], [a], [], {}, set(), TWO_PROJECTS[:1])
        [item] = out.needsPlan
        self.assertIn("a separate project this run does not cover", item["reason"])

    def test_fix_note_replaces_the_no_fix_reason(self):
        note = "fix exists above 4.17.23; npm audit does not name the version"
        out = cat.categorize([], [adv("lodash", "4.17.15", "", meta={"fixNote": note})], [], {}, set())
        self.assertEqual(out.needsPlan[0]["reason"], note)
        out = cat.categorize([], [adv("lodash", "4.17.15", "")], [], {}, set())
        self.assertEqual(out.needsPlan[0]["reason"], "security advisory with no fixed version")

    def test_fix_note_is_ignored_when_a_fix_is_known(self):
        advs = [
            adv("qs", "", "", meta={"fixNote": "npm audit does not name the version"}),
            adv("qs", "6.7.0", "6.16.1"),
        ]
        out = cat.categorize([], advs, [], {}, set())
        [item] = out.securityFixes
        self.assertNotIn("does not name", item["reason"])

    def test_merge_keeps_the_first_value_of_a_meta_key(self):
        advs = [
            adv("p", "1.0.0", "1.0.1", meta={"level": "symbol"}),
            adv("p", "1.0.0", "1.0.1", meta={"level": "module", "fixVia": "a@1.0.0"}),
        ]
        out = cat.categorize([], advs, [], {}, set())
        [item] = out.securityFixes
        self.assertEqual(item["advisory"]["meta"], {"level": "symbol", "fixVia": "a@1.0.0"})

    def test_versions_that_cannot_be_ordered_are_planned_not_skipped(self):
        for current, fixed in [("1.0", "1.0.0"), ("1.0.0+a", "1.0.0+b")]:
            with self.subTest(current=current, fixed=fixed):
                out = cat.categorize([], [adv("p", current, fixed)], [], {}, set())
                [item] = out.needsPlan
                self.assertEqual(item["reason"], f"cannot order {current} and fix {fixed}")
                self.assertEqual(item["bump"], "none")
                self.assertEqual(out.skipped + out.securityFixes, [])
        for current, fixed in [
            ("v0.0.0-20200116001909-b77594299b42", "v0.0.0-20220412211240-33da011f77ad"),
            ("2.0.0rc1", "2.0.0"),
            ("1.0.0-1", "1.0.0-2"),
        ]:
            with self.subTest(ordered_current=current, fixed=fixed):
                out = cat.categorize([], [adv("p", current, fixed)], [], {}, set())
                [item] = out.securityFixes
                self.assertEqual(item["bump"], "patch")
                self.assertEqual(out.needsPlan + out.skipped, [])
        for current, fixed in [
            ("v1.9.1", "1.9.1"),
            ("1.2.3", "1.2.3"),
            ("4.1.0", "3.2.16"),
            ("2.0.0", "2.0.0rc1"),
            ("1.0.0-1", "1.0.0"),  # implicit post-release: above the release
        ]:
            with self.subTest(current=current, fixed=fixed):
                out = cat.categorize([], [adv("p", current, fixed)], [], {}, set())
                [item] = out.skipped
                self.assertTrue(item["reason"].startswith("advisory already fixed"))
                self.assertEqual(out.needsPlan, [])

    def test_a_record_ordered_by_its_pseudo_version_takes_the_advisory_as_a_security_fix(self):
        old = "v0.0.0-20200116001909-b77594299b42"
        new = "v0.0.0-20220412211240-33da011f77ad"
        r = rec("golang.org/x/sys", old, new)
        self.assertEqual(r.bump, "patch")
        a = adv("golang.org/x/sys", old, new, ids=["GO-2022-0493"], ecosystem="go")
        out = cat.categorize([r], [a], [], {}, set())
        [item] = out.securityFixes
        self.assertEqual(item["reason"], "security fix (GO-2022-0493)")
        self.assertEqual(out.safe + out.needsPlan + out.skipped, [])

    def test_an_advisory_on_an_up_to_date_record_is_placed(self):
        pseudo = "v0.0.0-20200116001909-b77594299b42"
        fix = "v0.0.0-20220412211240-33da011f77ad"
        a = adv("golang.org/x/sys", pseudo, fix, ecosystem="go")
        out = cat.categorize([rec("golang.org/x/sys", pseudo, pseudo)], [a], [], {}, set())
        [item] = out.securityFixes
        self.assertEqual(item["reason"], "transitive security fix (HIGH)")
        self.assertEqual(out.skipped, [])
        out = cat.categorize([rec("p", "1.2.3", "1.2.3")], [adv("p", "1.2.3", "1.2.3")], [], {}, set())
        [item] = out.skipped
        self.assertTrue(item["reason"].startswith("advisory already fixed"))
        self.assertEqual(out.needsPlan + out.securityFixes + out.safe, [])
        out = cat.categorize([rec("p", "1.2.3", "1.2.3")], [], [], {}, set())
        self.assertEqual(out.skipped[0]["reason"], "up to date")
        out = cat.categorize([rec("p", "1.2.3", "1.2.3")], [adv("p", "1.2.3", "1.2.4")], [], {}, {(".", "p")})
        [item] = out.skipped
        self.assertEqual(item["reason"], "replace directive")
        self.assertIsNone(item["advisory"])
        [planned] = out.needsPlan
        self.assertTrue(planned["reason"].startswith("replaced module: a replace directive overrides p"))
        self.assertEqual(out.securityFixes, [])

    GIN = "github.com/gin-gonic/gin"

    def _gin(self, fixed="v1.9.1"):
        return adv(self.GIN, "v1.6.3", fixed, ids=["GO-2023-1737"], ecosystem="go")

    def _check_replaced_plan(self, out, tail):
        [item] = out.needsPlan
        self.assertTrue(
            item["reason"].startswith(f"replaced module: a replace directive overrides {self.GIN}"), item["reason"]
        )
        self.assertTrue(item["reason"].endswith(tail), item["reason"])
        self.assertEqual(item["advisory"]["ids"], ["GO-2023-1737"])
        self.assertEqual(out.securityFixes + out.safe, [])

    def test_a_finding_on_a_replaced_module_with_a_record_is_planned(self):
        record = rec(self.GIN, "v1.6.3", "v1.7.0")
        self.assertEqual(record.bump, "minor")
        out = cat.categorize([record], [self._gin()], [], {}, {(".", self.GIN)})
        [item] = out.skipped
        self.assertEqual(item["reason"], "replace directive")
        self.assertIsNone(item["advisory"])
        self._check_replaced_plan(out, "; advisory not applied (v1.6.3 -> v1.9.1)")

    def test_a_finding_on_a_replaced_module_without_a_record_is_planned(self):
        out = cat.categorize([], [self._gin()], [], {}, {(".", self.GIN)})
        self.assertEqual(out.skipped, [])
        self._check_replaced_plan(out, "; advisory not applied (v1.6.3 -> v1.9.1)")

    def test_a_replaced_advisory_without_current_borrows_the_records_version(self):
        a = adv(self.GIN, "", "v1.9.1", ids=["GO-2023-1737"], ecosystem="go")
        out = cat.categorize([rec(self.GIN, "v1.6.3", "v1.7.0")], [a], [], {}, {(".", self.GIN)})
        self._check_replaced_plan(out, "; advisory not applied (v1.6.3 -> v1.9.1)")

    def test_a_replaced_module_with_no_fix_says_so(self):
        out = cat.categorize([], [self._gin(fixed="")], [], {}, {(".", self.GIN)})
        self._check_replaced_plan(out, "; advisory not applied (v1.6.3 -> no fixed version)")

    def test_a_replaced_module_with_a_record_and_no_fix_is_planned(self):
        out = cat.categorize([rec(self.GIN, "v1.6.3", "v1.7.0")], [self._gin(fixed="")], [], {}, {(".", self.GIN)})
        self.assertEqual(len(out.skipped), 1)
        self._check_replaced_plan(out, "; advisory not applied (v1.6.3 -> no fixed version)")

    def test_a_replaced_up_to_date_record_is_skipped_without_the_advisory(self):
        out = cat.categorize([rec(self.GIN, "v1.6.3", "v1.6.3")], [self._gin()], [], {}, {(".", self.GIN)})
        [item] = out.skipped
        self.assertEqual(item["reason"], "replace directive")
        self.assertIsNone(item["advisory"])
        self._check_replaced_plan(out, "; advisory not applied (v1.6.3 -> v1.9.1)")

    def test_a_replaced_module_without_an_advisory_is_skipped_as_before(self):
        out = cat.categorize([rec(self.GIN, "v1.6.3", "v1.7.0")], [], [], {}, {(".", self.GIN)})
        self.assertEqual([i["reason"] for i in out.skipped], ["replace directive"])
        self.assertEqual(out.needsPlan + out.securityFixes + out.safe, [])

    def test_a_replace_directive_covers_only_its_own_project(self):
        projects = [{"dir": "a", "members": ["a"]}, {"dir": "b", "members": ["b"]}]
        records = [rec(self.GIN, "v1.6.3", "v1.7.0", location=f"{d}/go.mod") for d in "ab"]
        out = cat.categorize(records, [], [], {}, {("a", self.GIN)}, projects)
        self.assertEqual([i["project"] for i in out.skipped], ["a"])
        self.assertEqual([i["project"] for i in out.safe], ["b"])

    def test_a_record_short_of_the_fix_is_not_a_security_fix(self):
        out = cat.categorize([rec("p", "1.0.0", "1.0.1")], [adv("p", "1.0.0", "1.0.5", ids=["GHSA-1"])], [], {}, set())
        self.assertEqual([(i["latest"], i["reason"]) for i in out.safe], [("1.0.1", "patch update")])
        [item] = out.securityFixes
        self.assertEqual((item["latest"], item["kind"]), ("1.0.5", "transitive"))
        out = cat.categorize([rec("p", "1.0.0", "1.0.5")], [adv("p", "1.0.0", "1.0.5", ids=["GHSA-1"])], [], {}, set())
        self.assertEqual(out.safe, [])
        self.assertEqual([i["reason"] for i in out.securityFixes], ["security fix (GHSA-1)"])

    def test_a_finding_on_another_module_is_not_planned_as_replaced(self):
        out = cat.categorize([], [self._gin()], [], {}, {(".", "example.com/other")})
        self.assertEqual(out.needsPlan, [])
        self.assertEqual(len(out.securityFixes), 1)

    def test_an_up_to_date_record_lends_its_version_to_its_advisory(self):
        """Dependabot alerts carry no current version; the record knows it."""
        out = cat.categorize([rec("p", "1.2.3", "1.2.3")], [adv("p", "", "1.2.0")], [], {}, set())
        [item] = out.skipped
        self.assertTrue(item["reason"].startswith("advisory already fixed"))
        self.assertEqual(out.needsPlan + out.securityFixes + out.safe, [])

    def test_a_placed_up_to_date_advisory_item_shape(self):
        out = cat.categorize([rec("p", "1.2.3", "1.2.3")], [adv("p", "", "1.2.0", ids=["GHSA-1"])], [], {}, set())
        [item] = out.skipped
        self.assertEqual((item["name"], item["current"], item["latest"]), ("p", "1.2.3", "1.2.0"))
        self.assertEqual(item["kind"], "transitive")
        self.assertEqual(item["advisory"]["current"], "1.2.3")
        self.assertEqual(item["advisory"]["ids"], ["GHSA-1"])
        self.assertEqual(item["reason"], "advisory already fixed (1.2.3 >= 1.2.0)")


if __name__ == "__main__":
    unittest.main()

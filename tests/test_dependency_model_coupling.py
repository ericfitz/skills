# tests/test_dependency_model_coupling.py
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from discover_origins import DEPENDENCY_SKILLS, PROFILE_SKILLS, dependency_skill_refs

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "discover"
CATEGORIES = ["config", "network", "package", "platform", "security", "service"]
LAYER2 = ["dependency-report", "synthesize"]
ALL_SKILLS = sorted(CATEGORIES + LAYER2)
PLUGIN_ROOT_REF = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}(/[A-Za-z0-9_./-]+)")


def skill_path(name):
    return PLUGIN / "skills" / name / "SKILL.md"


SKILLS = [skill_path(n) for n in ALL_SKILLS]


def body(skill):
    return skill.read_text(encoding="utf-8")


def collapse_ws(text):
    """Collapse whitespace runs to a single space.

    These tests grep exact phrases out of prose. A mid-sentence line wrap
    breaks a raw substring match even though the wrap position carries no
    meaning — this has broken assertions here four times, and started
    deforming the prose it exists to check (skills carrying lines far past
    house wrap purely to keep a phrase contiguous). Comparing on collapsed
    whitespace fixes wrap sensitivity only; it does not touch case, which
    every call site already handles for itself before matching.
    """
    return re.sub(r"\s+", " ", text)


def assert_phrase_in(test_case, needle, haystack):
    test_case.assertIn(collapse_ws(needle), collapse_ws(haystack))


def assert_phrase_not_in(test_case, needle, haystack):
    test_case.assertNotIn(collapse_ws(needle), collapse_ws(haystack))


class TestSkillSet(unittest.TestCase):
    def test_all_eight_skills_exist(self):
        self.assertEqual(len(SKILLS), 8)
        for skill in SKILLS:
            with self.subTest(skill=skill.parent.name):
                self.assertTrue(skill.is_file())


class TestNoCrossPluginPathCoupling(unittest.TestCase):
    def test_no_skill_runs_the_inventory_script_by_path(self):
        """Before the merge this guarded against reaching into the other plugin's scripts by path. Both halves now live
        in one plugin, so a plugin-name path is no longer coupling; the guard that still means
        something is that dependency skills never run the project inventory script or import its
        library, and reach topology only by skill name."""
        for skill in SKILLS:
            with self.subTest(skill=skill.parent.name):
                text = body(skill)
                assert_phrase_not_in(self, "profile_inventory.py", text)
                assert_phrase_not_in(self, "inventorylib", text)

    def test_every_skill_names_profile_topology_as_a_skill(self):
        for skill in SKILLS:
            with self.subTest(skill=skill.parent.name):
                assert_phrase_in(self, "discover:topology", body(skill))

    def test_plugin_root_refs_stay_inside_this_plugin(self):
        for skill in SKILLS:
            for ref in PLUGIN_ROOT_REF.findall(body(skill)):
                with self.subTest(skill=skill.parent.name, ref=ref):
                    # Without this, ../discover/... resolves and passes exists().
                    self.assertNotIn("..", ref)
                    self.assertTrue((PLUGIN / ref.lstrip("/")).exists())

    def assert_one_way(self, skill):
        assert_phrase_not_in(self, "dependency-model", body(skill))
        self.assertEqual(dependency_skill_refs(body(skill)), [])

    def test_profile_skills_are_not_modified_to_know_about_this_plugin(self):
        """#48 AC 4: the dependency direction is one-way."""
        for skill in [REPO / "discover" / "skills" / name / "SKILL.md" for name in PROFILE_SKILLS]:
            with self.subTest(skill=skill.parent.name):
                self.assert_one_way(skill)

    def test_one_way_guard_rejects_a_profile_skill_invoking_a_dependency_skill(self):
        """Negative fixture: a profile skill that invokes discover:synthesize must fail the guard."""
        with tempfile.TemporaryDirectory() as tmp:
            skill = Path(tmp) / "stack" / "SKILL.md"
            skill.parent.mkdir()
            skill.write_text("---\nname: stack\n---\n\nThen invoke `discover:synthesize`.\n", encoding="utf-8")
            with self.assertRaises(AssertionError):
                self.assert_one_way(skill)

    def test_skill_list_matches_the_origin_list(self):
        self.assertEqual(ALL_SKILLS, sorted(DEPENDENCY_SKILLS))


class TestEachSkillOwnsItsCategory(unittest.TestCase):
    """Category-scoped: only the six discovery skills emit a `discovery`
    envelope with their own per-category contract. The two layer-2 skills
    consume that envelope and emit `synthesis` instead — see
    TestLayer2SkillsNameTheirDependencies."""

    def test_each_skill_names_its_own_contract_and_example(self):
        for category in CATEGORIES:
            with self.subTest(skill=category):
                text = body(skill_path(category))
                assert_phrase_in(self, f"contracts/{category}.schema.json", text)
                assert_phrase_in(self, f"examples/{category}.example.json", text)

    def test_each_skill_names_the_shared_envelope(self):
        for category in CATEGORIES:
            with self.subTest(skill=category):
                assert_phrase_in(self, "discovery.schema.json", body(skill_path(category)))


class TestLayer2SkillsNameTheirDependencies(unittest.TestCase):
    def test_both_layer2_skills_name_the_synthesis_contract(self):
        for skill in LAYER2:
            with self.subTest(skill=skill):
                assert_phrase_in(self, "synthesis.schema.json", body(skill_path(skill)))

    def test_report_names_synthesize(self):
        assert_phrase_in(self, "synthesize", body(skill_path("dependency-report")))

    def test_synthesize_names_depgraph(self):
        assert_phrase_in(self, "depgraph.py", body(skill_path("synthesize")))

    def test_synthesize_names_health_script(self):
        assert_phrase_in(self, "scripts/health.py", body(skill_path("synthesize")))


class TestDisciplineIsStatedInEverySkill(unittest.TestCase):
    def test_every_skill_states_it_is_read_only(self):
        for skill in SKILLS:
            with self.subTest(skill=skill.parent.name):
                assert_phrase_in(self, "read-only", body(skill).lower())

    def test_every_skill_states_null_is_not_confirmed_absent(self):
        """D1: layer 3 reads a null as a candidate gap. Layer 1 must not have
        decided it is a real one."""
        for skill in SKILLS:
            with self.subTest(skill=skill.parent.name):
                text = body(skill).lower()
                assert_phrase_in(self, "no declaration was found", text)
                assert_phrase_in(self, "confirmed absent", text)

    def test_every_skill_distinguishes_an_empty_list_from_a_failed_scan(self):
        for skill in SKILLS:
            with self.subTest(skill=skill.parent.name):
                text = body(skill).lower()
                assert_phrase_in(self, "failed", text)
                assert_phrase_in(self, "legitimate finding", text)

    def test_no_skill_promises_criticality_or_remediation(self):
        # Patterns, not plain substrings: "blast radius" and "blast-radius"
        # are the same promise (C1), and "rank"/"ranking"/"ranked"/"ranks"
        # are the same promise too (C2).
        banned = (
            r"criticality",
            r"blast[- ]radius",
            r"remediation",
            r"monitoring gap",
            r"chaos test",
            r"\brank(?:s|ing|ed)?\b",
        )
        # Word-boundary patterns: a bare substring match ("not " inside
        # "cannot ", "never" inside "whenever") would count prose as a
        # disclaimer that never disclaimed anything.
        disclaim_markers = (r"\bno\b", r"\bnot\b", r"\bnever\b", r"\bdo not\b")
        for skill in SKILLS:
            text = body(skill).lower()
            for pattern in banned:
                with self.subTest(skill=skill.parent.name, pattern=pattern):
                    # Allowed only where every occurrence sits in a line that
                    # disclaims it — a single disclaiming line must not give
                    # cover to a later line that promises the word outright.
                    # (Scoped per physical line by design, not the phrase
                    # helper above: a disclaimer and the word it disclaims
                    # are expected to sit together, so line boundaries here
                    # are meaningful rather than incidental wrapping, and
                    # collapse_ws must not be used here for the same reason.)
                    for line in text.splitlines():
                        if not re.search(pattern, line):
                            continue
                        self.assertTrue(
                            any(re.search(pat, line) for pat in disclaim_markers),
                            f"{skill.parent.name} promises {pattern!r}: {line}",
                        )


class TestSecuritySkillCarriesTheCredentialRule(unittest.TestCase):
    def test_security_skill_forbids_reading_values_and_keys_dir(self):
        text = body(skill_path("security"))
        assert_phrase_in(self, "~/.keys/", text)
        lower = text.lower()
        assert_phrase_in(self, "never read a secret", lower)
        assert_phrase_in(self, "stringdata", lower)


class TestPackageSkillHonoursSyftsLimits(unittest.TestCase):
    def test_package_skill_requires_the_exclusions(self):
        text = body(skill_path("package"))
        assert_phrase_in(self, "--exclude", text)
        assert_phrase_in(self, "270", text)

    def test_package_skill_documents_file_level_evidence(self):
        text = body(skill_path("package")).lower()
        assert_phrase_in(self, "no line number", text)


class TestLifecycleInstructions(unittest.TestCase):
    """Spec pin: an unenforced classification is how two skills come to
    disagree about the same entry."""

    RUN_CONSTANT: ClassVar[list[str]] = ["service", "network", "config", "security", "platform"]

    def test_platform_allows_build_only_for_ci_runner_facts(self):
        """Owner decision 2026-09-28 (#81): CI-runner facts are `build`;
        the exception must stay narrow and be stated in the skill."""
        text = body(skill_path("platform"))
        self.assertRegex(text, r"CI/build environment[^.]*`lifecycle: build`")
        assert_phrase_in(self, "stay `run`", text)

    def test_the_constant_categories_say_run(self):
        """D3 (user correction): arch, os, and runtime-version constrain the
        runtime environment, not the build environment, so every
        `details.kind` on a platform entry is `run` too -- platform joins
        the other constant categories rather than splitting by kind."""
        for category in self.RUN_CONSTANT:
            text = body(skill_path(category))
            with self.subTest(skill=category):
                self.assertRegex(text, r"`lifecycle`[^\n]*`run`")

    def test_package_defers_to_pkglifecycle_and_says_syft_cannot(self):
        text = body(skill_path("package"))
        assert_phrase_in(self, "pkglifecycle.py", text)
        assert_phrase_in(self, "syft cannot", text.lower())

    def test_no_skill_mentions_a_third_lifecycle_value(self):
        for skill in ALL_SKILLS:
            text = body(skill_path(skill))
            with self.subTest(skill=skill):
                assert_phrase_not_in(self, "`both`", text)


class TestFailabilityRuleIsStated(unittest.TestCase):
    """Spec pin, both ends: a bundled library must not enter health, a
    dynamically loaded package must. These are the two cases a category
    filter would have got wrong in opposite directions."""

    def test_synthesize_states_the_failability_test_not_a_category_filter(self):
        text = body(skill_path("synthesize")).lower()
        assert_phrase_in(self, "fail independently while the process is up", text)
        assert_phrase_in(self, "not by `lifecycle`", text)

    def test_synthesize_names_both_ends_explicitly(self):
        text = body(skill_path("synthesize")).lower()
        assert_phrase_in(self, "bundled", text)
        assert_phrase_in(self, "dynamically loaded", text)
        assert_phrase_in(self, "loading site", text)


class TestSynthesizeTakesTheDynamicCondition(unittest.TestCase):
    def test_synthesize_takes_the_dynamic_condition_from_the_script(self):
        text = body(skill_path("synthesize")).lower()
        assert_phrase_in(self, "`details.loading_sites`", text)
        assert_phrase_in(self, "never add one by hand", text)
        assert_phrase_not_in(self, "nothing in layer 1 today records one", text)

    def test_report_scopes_package_confidence_to_loading_sites(self):
        text = body(skill_path("dependency-report")).lower()
        assert_phrase_in(self, "qualifies only its loading sites", text)
        assert_phrase_in(self, "in place of the incomplete-list sentence", text)

    def test_architecture_and_readme_mention_loading_sites(self):
        arch = (REPO / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
        row = next(line for line in arch.splitlines() if line.startswith("| `package` |"))
        self.assertIn("`depscan.py` index", row)
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        bullet = next(line for line in readme.splitlines() if line.startswith("- **package**"))
        self.assertIn("dynamically", bullet)


class TestRegistration(unittest.TestCase):
    def test_plugin_manifest_is_semver_and_named_for_its_directory(self):
        data = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(data["name"], "discover")
        self.assertRegex(data["version"], r"^\d+\.\d+\.\d+$")

    def test_marketplace_entry_exists_in_the_development_category(self):
        data = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        entry = next(p for p in data["plugins"] if p["name"] == "discover")
        self.assertEqual(entry["source"], "./discover")
        self.assertEqual(entry["category"], "development")

    def test_verify_script_declares_the_plugin_with_its_full_skill_list(self):
        text = (REPO / "scripts" / "verify-marketplace.sh").read_text(encoding="utf-8")
        self.assertIn(
            '"discover:development:access-matrix,config,dependency-model,dependency-report,docs,exposure,journeys,network,package,personas,platform,'
            'resilience,security,service,stack,synthesize,topology"',
            text,
        )
        self.assertIn("discover/scripts/depscan.py", text)
        self.assertIn("discover/scripts/depgraph.py", text)
        self.assertIn("discover/scripts/health.py", text)
        self.assertIn("discover/scripts/pkglifecycle.py", text)
        for name in ("resilience_evidence", "resilience_check", "resilience_report", "exposure", "exposure_report"):
            self.assertIn(f"discover/scripts/{name}.py", text)

    def test_requirements_declare_syft_as_required(self):
        data = json.loads((PLUGIN / "requirements.json").read_text(encoding="utf-8"))
        self.assertEqual(data["plugin"], "discover")
        syft = next(t for t in data["tools"] if t["name"] == "syft")
        self.assertTrue(syft["required"])
        self.assertIsInstance(syft["probe"], list)

    def test_requirements_declare_mmdc_as_optional(self):
        data = json.loads((PLUGIN / "requirements.json").read_text(encoding="utf-8"))
        mmdc = next(t for t in data["tools"] if t["name"] == "mmdc")
        self.assertFalse(mmdc["required"])
        self.assertIsInstance(mmdc["probe"], list)

    def test_readme_documents_the_plugin(self):
        text = (REPO / "README.md").read_text(encoding="utf-8")
        self.assertIn("### discover", text)
        self.assertIn("Eleven plugins", text)
        for skill in ALL_SKILLS:
            with self.subTest(skill=skill):
                self.assertIn(f"**{skill}**", text)


class TestSharedIdList(unittest.TestCase):
    def test_every_discovery_skill_points_at_ids_json(self):
        for category in CATEGORIES:
            with self.subTest(skill=category):
                self.assertIn("ids.json", body(skill_path(category)))

    def test_service_skill_never_shortens_listed_ids(self):
        text = collapse_ws(body(skill_path("service")))
        self.assertIn("never shorten", text)
        self.assertNotIn("a stable slug built from the service's name and role", text)

    def test_service_keeps_topology_named_services_whole(self):
        text = collapse_ws(body(skill_path("service")))
        self.assertIn("each topology-named service stays one entry", text)
        self.assertIn("only for something the topology does not name", text)

    def test_synthesize_runs_idmap(self):
        text = body(skill_path("synthesize"))
        self.assertIn("idmap.py", text)
        self.assertIn("--run <run_id>", text[text.index("idmap.py") :])
        self.assertNotIn("--write", text)

    def test_running_discovery_order(self):
        text = (PLUGIN / "references" / "running-discovery.md").read_text(encoding="utf-8")
        text = text[text.index("## The sequence") :]
        scan = text.index("depscan.py")
        topology = text.index("discover:topology", scan)
        idmap = text.index("idmap.py", topology)
        self.assertLess(scan, topology)
        self.assertLess(topology, idmap)

    def test_dependency_report_names_no_output_flag(self):
        text = collapse_ws(body(skill_path("dependency-report")))
        self.assertNotIn("--out", text)
        self.assertIn("runfiles.py publish [path] --run <run_id> dependencies.md", text)
        self.assertIn("runfiles.py scratch [path] --run <run_id> --skill discover:dependency-report", text)
        self.assertNotIn("/tmp/", text)
        self.assertNotIn("--out", body(skill_path("dependency-model")))

    def test_report_frontmatter_and_catalog_name_publishing_not_an_output_flag(self):
        head = body(skill_path("dependency-report")).split("---")[1]
        self.assertNotIn("--out", head)
        self.assertIn("publishes it to docs/dependencies.md", head)
        arch = (REPO / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
        row = next(ln for ln in arch.splitlines() if ln.startswith("| `dependency-report` | Renders"))
        self.assertNotIn("--out", row)
        self.assertIn("published to `docs/dependencies.md`", row)

    def test_architecture_states_who_fills_required_for(self):
        arch = collapse_ws((REPO / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8"))
        self.assertNotIn("refining only `required_for`", arch)
        self.assertIn("used_by", arch)
        self.assertIn("ids.json", arch)


class TestScanConfidenceIsCarriedAndStated(unittest.TestCase):
    def test_scan_reading_skills_copy_scan_from_the_index(self):
        for name in ("service", "config", "security", "platform", "network"):
            with self.subTest(skill=name):
                text = body(skill_path(name)).lower()
                assert_phrase_in(self, "`scan_version`", text)
                assert_phrase_in(self, "`coverage.confidence`", text)
                assert_phrase_in(self, "copied unchanged", text)

    def test_synthesize_carries_provenance_unchanged(self):
        text = body(skill_path("synthesize")).lower()
        assert_phrase_in(self, "`inventory.provenance`", text)
        assert_phrase_in(self, "never raise a confidence", text)
        assert_phrase_in(self, "invalid scan provenance", text)

    def test_architecture_and_readme_mention_scan_confidence(self):
        arch = (REPO / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
        row = next(ln for ln in arch.splitlines() if ln.startswith("| `dependency-report` | Renders"))
        self.assertIn("scan confidence", row)
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        bullet = next(ln for ln in readme.splitlines() if ln.startswith("- **dependency-report**"))
        self.assertIn("scan confidence", bullet)

    def test_report_states_non_high_confidence(self):
        text = body(skill_path("dependency-report")).lower()
        assert_phrase_in(self, "`inventory.provenance`", text)
        assert_phrase_in(self, "not `high`", text)
        assert_phrase_in(self, "not recorded", text)
        assert_phrase_in(self, "never present a low-confidence result as settled", text)
        assert_phrase_in(self, "none found", text)
        assert_phrase_in(self, "a missing condition is not evidence that none exists", text)
        assert_phrase_in(self, "the categories whose scan confidence is not `high`", text)


class TestPackageRecordsLoadingSites(unittest.TestCase):
    def test_package_skill_records_loading_sites_from_the_scan(self):
        text = body(skill_path("package")).lower()
        for needle in (
            "`findings.dynamic_loads`",
            "`details.loading_sites`",
            "`path_class: first-party`",
            "never invent",
            "dynamic-loading-signatures.md",
            "`scan_version`",
            "`coverage.confidence`",
        ):
            with self.subTest(needle=needle):
                assert_phrase_in(self, needle, text)
        assert_phrase_not_in(self, "`scan: null`", text)


class TestSynthesisIsSavedAndReadFromTheRunDir(unittest.TestCase):
    def test_dependency_report_takes_the_runs_sealed_synthesis(self):
        text = collapse_ws(body(skill_path("dependency-report")))
        for needle in (
            "if the run has no sealed `synthesis.json`",
            "Take the sealed `synthesis.json` of the run",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)
        self.assertNotIn("you were handed", text)
        self.assertNotIn("not handed a `synthesis`", text)

    def test_synthesize_has_an_output_location_clause(self):
        text = collapse_ws(body(skill_path("synthesize")))
        self.assertLess(text.index("## Output location"), text.index("## Procedure"))
        for needle in (
            "Draft the contract with `runfiles.py draft [path] --run <run_id> synthesis.json`",
            "Reply with the run id, the sealed path that prints and the summary, never the contract text",
            "Never write into the target repo",
            "seal it (`validate.py synthesis --run <run_id>`",
            "Then reply with the path and a short prose summary",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)
        self.assertNotIn("6. Emit the contract", text)

    def test_synthesize_never_writes_another_skills_contract(self):
        text = collapse_ws(body(skill_path("synthesize")))
        for needle in (
            "(exit 0 = valid and sealed) before replying.",
            "it seals `topology.json` in the run and invokes `discover:stack` with the same `--run <run_id>`,"
            " which seals `stack.json`",
            "each with `--run <run_id>` and the target",
            "Each seals its envelope as `<category>.json` in the run and replies with the run id, the sealed path and a summary",
            "never rewrite an envelope from a reply",
            "still saves its file",
            "name the missing file and invoke that skill again",
            "use only the path each skill reports in this run",
            "treat a skill whose reply names no path, or a path that is absent, as missing",
        ):
            with self.subTest(needle=needle):
                assert_phrase_in(self, needle, text)
        for stale in (
            "before returning it",
            "save their contracts to",
            "save its emitted envelope JSON",
            "take its envelope",
            "save it as emitted",
        ):
            with self.subTest(stale=stale):
                assert_phrase_not_in(self, stale, text)

    def test_synthesize_output_location_guards_a_moved_ref(self):
        text = collapse_ws(body(skill_path("synthesize")))
        section = text[text.index("## Output location") : text.index("## Procedure")]
        for needle in (
            "This skill always works in a run: handed the envelopes without `--run`, open one as Usage says",
            "Never write into the target repo",
        ):
            with self.subTest(needle=needle):
                assert_phrase_in(self, needle, section)
        assert_phrase_not_in(self, "depscan.py` with `--write`", section)

    def test_synthesize_says_the_contract_carries_the_runs_id(self):
        text = collapse_ws(body(skill_path("synthesize")))
        assert_phrase_in(self, "as exact JSON with `run_id` set to the run's id", text)

    def test_synthesize_says_how_to_write_the_file(self):
        text = body(skill_path("synthesize"))
        assert_phrase_in(
            self,
            "Write it to the draft path `runfiles.py draft` printed, with the file-writing tool, as exact JSON with `run_id` set to the run's id, and seal it",
            text,
        )

    def test_architecture_contract_row_covers_producers_that_always_have_a_run_dir(self):
        arch = (REPO / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
        row = next(line for line in arch.splitlines() if line.startswith("| **Contract** |"))
        for needle in (
            "Every producer works in a run: handed `--run <id>` it calls `runfiles.py join`, otherwise `runfiles.py open`",
            "A skill that invokes another hands it `--run <id>` and the target, never a directory",
        ):
            with self.subTest(needle=needle):
                assert_phrase_in(self, needle, row)

    def test_discover_consumers_read_the_saved_file(self):
        expected = {
            "resilience": ["take the `synthesis.json` path it reports"],
            "dependency-report": [
                "read the `synthesis.json` it seals",
                "read the `synthesis.json` whose path it reports",
            ],
            "dependency-model": ["It finds the sealed `synthesis.json` in the run"],
        }
        for name, needles in expected.items():
            text = collapse_ws(body(skill_path(name)))
            for needle in needles:
                with self.subTest(skill=name, needle=needle):
                    self.assertIn(needle, text)
            for stale in ("take what it emits", "take the contract it emits"):
                with self.subTest(skill=name, stale=stale):
                    self.assertNotIn(stale, text)

    def test_architecture_names_the_saved_synthesis_file(self):
        arch = (REPO / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
        row = next(line for line in arch.splitlines() if line.startswith("| `synthesize` |"))
        self.assertIn("`synthesis` contract, sealed in the run as `synthesis.json`", row)


class TestDiscoverySkillsSaveTheirOwnEnvelope(unittest.TestCase):
    def test_each_skill_saves_validates_and_replies_with_the_path(self):
        for category in CATEGORIES:
            text = collapse_ws(body(skill_path(category)))
            with self.subTest(skill=category):
                self.assertLess(text.index("## Usage"), text.index("## Output location"))
                self.assertLess(text.index("## Output location"), text.index("## Procedure"))
                for needle in (
                    f"Claim the draft with `runfiles.py draft [path] --run <run_id> {category}.json`",
                    f"`validate.py discovery --run <run_id> {category}.json`: it seals a valid draft as",
                    "Reply with the run id, the sealed path and the summary, never the envelope text",
                    "This skill always has a run dir",
                    'An envelope whose `status` is `"failed"` is drafted and sealed the same way',
                    "Never write into the target repo",
                    f"(`validate.py discovery --run <run_id> {category}.json`, exit 0 = sealed)",
                    "Then reply with the run id, the sealed path and a short prose summary",
                    "(exit 0 = sealed) before replying.",
                    "Handed `--run <id>`, run `runfiles.py join [path] --run <id>`",
                    "otherwise run `runfiles.py open [path] [--ref <branch>]",
                ):
                    self.assertIn(needle, text)
                for stale in (
                    "Emit the full envelope",
                    "before returning it",
                    "by another of the six discovery skills",
                ):
                    self.assertNotIn(stale, text)

    def test_package_saves_its_failed_envelope_when_syft_is_missing(self):
        text = collapse_ws(body(skill_path("package")))
        self.assertIn('save the envelope with `status: "failed"`', text)
        self.assertNotIn('emit the envelope with `status: "failed"`', text)

    def test_the_reflowed_steps_keep_the_sections_that_follow_them(self):
        """A step rewritten in place must not swallow the heading and list that come after it."""
        for category in CATEGORIES:
            lines = skill_path(category).read_text(encoding="utf-8").splitlines()
            for heading in ("## Output location", "## Procedure", "## Rules"):
                with self.subTest(skill=category, heading=heading):
                    self.assertIn(heading, lines)
        lines = skill_path("security").read_text(encoding="utf-8").splitlines()
        self.assertIn("## The credential rule", lines)
        start = lines.index("## The credential rule")
        end = lines.index("## Rules")
        bullets = [line for line in lines[start:end] if line.startswith("- ")]
        self.assertEqual(len(bullets), 4)
        self.assertTrue(bullets[0].startswith("- **Never read a secret's value.**"))
        self.assertTrue(bullets[1].startswith("- **Never open a file under `~/.keys/`.**"))

    def test_topology_hands_the_run_on_to_stack(self):
        text = collapse_ws(body(skill_path("topology")))
        self.assertIn("`discover:stack`, invoked with `--run <run_id>` and the target, saves its contract", text)
        self.assertIn("saves its contract as `stack.json` in the same run", text)


class TestFinalReviewWording(unittest.TestCase):
    def test_dependency_report_does_not_say_synthesize_saved_the_envelopes(self):
        text = collapse_ws(body(skill_path("dependency-report")))
        assert_phrase_not_in(self, "`synthesize` saved its envelopes in", text)
        assert_phrase_in(self, "`runfiles.py path [path] --run <run_id> synthesis.json`", text)

    def test_exposure_docstring_says_a_refused_run_writes_nothing_separately(self):
        text = " ".join((REPO / "discover" / "scripts" / "exposure.py").read_text(encoding="utf-8").split())
        assert_phrase_not_in(self, "and then writes nothing", text)
        assert_phrase_in(self, "A refused run writes nothing.", text)


if __name__ == "__main__":
    unittest.main()

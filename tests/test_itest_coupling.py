import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from discover_origins import PROFILE_SKILLS as PROFILE_SKILL_NAMES

REPO = Path(__file__).resolve().parents[1]
ITEST_SKILLS = sorted((REPO / "test-integration" / "skills").glob("*/SKILL.md"))
PLAN = REPO / "test-integration" / "skills" / "integration-test-plan" / "SKILL.md"
PROFILE_SKILLS = [REPO / "discover" / "skills" / name / "SKILL.md" for name in PROFILE_SKILL_NAMES]


class TestCrossPluginCoupling(unittest.TestCase):
    def test_design_saves_the_scenario_set_with_conflicts_and_gaps(self):
        flat = " ".join(PLAN.read_text(encoding="utf-8").split())
        self.assertIn("`runfiles.py draft [path] --run <run_id> scenarios.json`", flat)
        self.assertIn("validate_contract.py --run <run_id> scenarios.json`", flat)
        self.assertNotIn("<run_dir>", flat)
        self.assertIn("`coverage_gaps[]`", flat)
        self.assertIn('`contract_version` `"1.1.0"`', flat)

    def test_itest_skills_exist(self):
        self.assertEqual(
            [p.parent.name for p in ITEST_SKILLS],
            ["chaos-plan", "conventions", "critique", "integration-test-plan", "state"],
        )

    def test_itest_never_references_the_inventory_script(self):
        for skill in ITEST_SKILLS:
            with self.subTest(skill=skill.parent.name):
                text = skill.read_text(encoding="utf-8")
                self.assertNotIn(
                    "profile_inventory.py", text.replace("Never invoke `discover`'s inventory script by path.", "")
                )

    def test_itest_plugin_root_refs_stay_inside_itest(self):
        for skill in ITEST_SKILLS:
            for ref in re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}(/[A-Za-z0-9_./-]+)", skill.read_text(encoding="utf-8")):
                with self.subTest(skill=skill.parent.name, ref=ref):
                    # Without this, ../discover/... resolves and passes exists().
                    self.assertNotIn("..", ref)
                    self.assertTrue((REPO / "test-integration" / ref.lstrip("/")).exists())

    def test_profile_skills_never_reference_itest(self):
        for skill in PROFILE_SKILLS:
            with self.subTest(skill=skill.parent.name):
                self.assertNotIn("test-integration", skill.read_text(encoding="utf-8"))

    def test_design_preflights_all_five_profile_skills(self):
        text = (REPO / "test-integration" / "skills" / "integration-test-plan" / "SKILL.md").read_text(encoding="utf-8")
        for name in ("discover:stack", "discover:docs", "discover:topology", "discover:journeys", "discover:personas"):
            with self.subTest(skill=name):
                self.assertIn(name, text)

    def test_design_runs_docs_in_the_main_session(self):
        text = PLAN.read_text(encoding="utf-8")
        phase2 = text[text.index("## Phase 2") : text.index("## Phase 3")]
        self.assertIn("main session", phase2)

    def test_design_runs_personas_before_journeys(self):
        text = PLAN.read_text(encoding="utf-8")
        phase3 = text[text.index("## Phase 3") : text.index("## Phase 4")]
        self.assertIn("discover:personas", phase3)
        self.assertLess(phase3.index("discover:personas"), phase3.index("discover:journeys"))

    def test_gate_confirms_personas_and_clustered_journeys(self):
        text = PLAN.read_text(encoding="utf-8")
        phase5 = text[text.index("## Phase 5") : text.index("## Phase 6")].lower()
        for word in ("persona", "cluster", "trimmed", "restore"):
            with self.subTest(word=word):
                self.assertIn(word, phase5)

    def test_confirmed_block_is_single_and_holds_personas(self):
        text = PLAN.read_text(encoding="utf-8")
        phase5 = text[text.index("## Phase 5") : text.index("## Phase 6")]
        self.assertIn("only fenced", phase5)
        self.assertTrue('"personas"' in phase5 or "`personas`" in phase5)

    def test_gate_restore_and_selfcheck_cover_contractrefs_rules(self):
        text = PLAN.read_text(encoding="utf-8")
        phase5 = " ".join(text[text.index("## Phase 5") : text.index("## Phase 6")].split())
        for needle in (
            'restored journey is written with `status: "kept"` and no `trim_reason`',
            "remove every left-trimmed journey id from `clusters[].journey_ids`",
            "`assumptions[].persona_ids`",
            "`user_supplied` or an assumption",
            "`clusters` must be present whenever `personas` is",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, phase5)

    def test_phase3_subagents_save_contracts_to_the_run_dir(self):
        text = PLAN.read_text(encoding="utf-8")
        phase3 = " ".join(text[text.index("## Phase 3") : text.index("## Phase 4")].split())
        self.assertNotIn("return only the contract JSON", phase3)
        self.assertIn("save", phase3)
        self.assertIn("path and a short summary", phase3)
        self.assertIn("Phase 5 reads", phase3)

    def test_phase3_names_every_saved_file_and_phase6_reads_them(self):
        text = PLAN.read_text(encoding="utf-8")
        phase3 = " ".join(text[text.index("## Phase 3") : text.index("## Phase 4")].split())
        for name in ("topology", "personas", "journeys", "conventions", "critique", "state"):
            with self.subTest(phase=3, name=name):
                self.assertIn(f"`{name}.json`", phase3)
        self.assertIn("Phase 6 reads", phase3)
        intro = text[text.index("## Phase 6") :].split("1. **Boundary selection.**", 1)[0]
        intro = " ".join(intro.split())
        for name in ("conventions", "critique", "state"):
            with self.subTest(phase=6, name=name):
                self.assertIn(f"`{name}.json`", intro)
                self.assertNotIn(f"`<run_dir>/{name}.json`", intro)
        self.assertIn("`runfiles.py path [path] --run <run_id> conventions.json` prints, and likewise", intro)
        # topology.json is a run file: its path comes from the resolver, never composed
        self.assertIn("`runfiles.py path [path] --run <run_id> topology.json`", intro)
        self.assertNotIn("`<run_dir>/topology.json`", intro)
        self.assertIn("with the file tools", intro)

    def test_each_contract_skill_drafts_and_seals(self):
        for name in ("conventions", "critique", "state"):
            with self.subTest(skill=name):
                path = REPO / "test-integration" / "skills" / name / "SKILL.md"
                text = " ".join(path.read_text(encoding="utf-8").split())
                self.assertIn(f"`runfiles.py draft [path] --run <run_id> {name}.json`", text)
                self.assertIn(f"validate_contract.py --run <run_id> {name}.json`", text)
                self.assertIn("`run_id` set to the run's id", text)
                self.assertIn("Never write into the target repo", text)
                self.assertNotIn("<run_dir>", text)
                self.assertLess(text.index("## Output location"), text.index("## Procedure"))
        plan = " ".join(PLAN.read_text(encoding="utf-8").split())
        for key, seal in (
            ("scenarios.json", "validate_contract.py --run <run_id> scenarios.json`"),
            ("journeys.md", "`runfiles.py seal [path] --run <run_id> journeys.md`"),
        ):
            with self.subTest(skill="integration-test-plan", key=key):
                self.assertIn(f"`runfiles.py draft [path] --run <run_id> {key}`", plan)
                self.assertIn(seal, plan)

    def test_the_plan_publishes_journeys_through_the_resolver(self):
        text = " ".join(PLAN.read_text(encoding="utf-8").split())
        phase5 = text[text.index("## Phase 5") : text.index("## Phase 6")]
        self.assertIn("`runfiles.py publish [path] --run <run_id> journeys.md`", phase5)
        self.assertLess(phase5.index("`runfiles.py seal [path] --run <run_id> journeys.md`"), phase5.index("publish"))
        self.assertNotIn("write it to `docs/journeys.md`", text)
        self.assertNotIn("write the document to `docs/journeys.md`", text)
        self.assertIn("`Run <run_id>`", phase5)

    def test_absent_file_clauses_name_keys(self):
        text = " ".join(PLAN.read_text(encoding="utf-8").split())
        phase3 = text[text.index("## Phase 3") : text.index("## Phase 4")]
        phase6 = text[text.index("## Phase 6") : text.index("1. **Boundary selection.**")]
        report = text[text.index("9. **Run report.**") :]
        for where, clause in (("phase 5", phase3), ("phase 6", phase6)):
            with self.subTest(where=where):
                self.assertIn("is absent, name the missing", clause)
                self.assertIn("re-run", clause)
        self.assertIn("`personas.json` or `journeys.json` is absent", phase3)
        self.assertIn("If one of the four is absent", phase6)
        for key in ("topology.json", "conventions.json", "critique.json", "state.json"):
            self.assertIn(f"`{key}`", phase6 + " " + phase3)
        self.assertIn("If `stack.json`, `docs.json` or `topology.json` is absent", report)
        self.assertIn("re-run its phase (Phase 1, 2 or 3)", report)

    def test_critique_emits_an_empty_assessed_list_as_output_location_says(self):
        raw = (REPO / "test-integration" / "skills" / "critique" / "SKILL.md").read_text(encoding="utf-8")
        flat = " ".join(raw.split())
        step1 = flat.split("1. Select the integration and e2e test files.", 1)[1].split("2. Read each file", 1)[0]
        self.assertIn("empty `assessed` list: emit it as Output location says", step1)
        self.assertNotIn("emit an empty `assessed` list", flat)

    def test_phase1_opens_the_run_first_and_stack_saves_there(self):
        text = PLAN.read_text(encoding="utf-8")
        phase1 = " ".join(text[text.index("## Phase 1") : text.index("## Phase 2")].split())
        self.assertLess(phase1.index("runfiles.py open"), phase1.index("Invoke `discover:stack`"))
        self.assertIn("Hand it `--run <run_id>`: it seals its contract as `stack.json` in the run", phase1)
        self.assertNotIn("runfiles.py path", phase1)  # the report finds the file by run; nothing is handed on

    def test_phase3_reply_carries_each_saved_files_path(self):
        text = PLAN.read_text(encoding="utf-8")
        raw3 = text[text.index("## Phase 3") : text.index("## Phase 4")]
        phase3 = " ".join(raw3.split())
        self.assertIn("each saved file's path and a short summary (the journeys subagent saves two files)", phase3)
        self.assertNotIn("and the subagent\n", raw3)

    def test_phase6_names_a_missing_saved_file_and_reruns_its_phase(self):
        text = PLAN.read_text(encoding="utf-8")
        intro = text[text.index("## Phase 6") :].split("1. **Boundary selection.**", 1)[0]
        intro = " ".join(intro.split())
        for needle in (
            "If one of the four is absent, name the missing file and re-run that Phase 3 discovery",
            "never rebuild a contract from a subagent's summary",
            "never start step 1 without all four",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, intro)

    def test_approved_journeys_wording_is_gone(self):
        self.assertNotIn("approved journeys", PLAN.read_text(encoding="utf-8"))

    def test_design_documents_the_human_gate(self):
        text = (
            (REPO / "test-integration" / "skills" / "integration-test-plan" / "SKILL.md")
            .read_text(encoding="utf-8")
            .lower()
        )
        self.assertIn("gate", text)
        self.assertIn("subagents cannot ask", text)

    def test_design_maps_requirements_to_journeys_before_the_gate(self):
        """Cross-cutting requirements only exist relative to the journey set, so the
        mapping has to happen in the main context before the user is asked."""
        text = (
            (REPO / "test-integration" / "skills" / "integration-test-plan" / "SKILL.md")
            .read_text(encoding="utf-8")
            .lower()
        )
        self.assertIn("gate prep", text)
        self.assertIn("cross-cutting", text)

    def test_design_writes_confirmed_journeys_doc_after_the_gate(self):
        """Issue #45: the confirmed journeys must be persisted to docs/journeys.md
        after the Phase 5 human gate, not left in chat (discover:journeys stays a
        pure proposer)."""
        text = (REPO / "test-integration" / "skills" / "integration-test-plan" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("docs/journeys.md", text)
        lower = text.lower()
        # The write is documented inside/after the human gate, not during discovery.
        self.assertGreater(lower.index("docs/journeys.md"), lower.index("phase 5"))
        # Journeys the user adds at the gate carry the user_supplied marker.
        self.assertIn("user_supplied", text)
        # Existing docs are never silently clobbered.
        self.assertIn("overwrit", lower)

    def test_design_offers_conflict_disposition_without_building_a_mechanism(self):
        text = (
            (REPO / "test-integration" / "skills" / "integration-test-plan" / "SKILL.md")
            .read_text(encoding="utf-8")
            .lower()
        )
        self.assertIn("doc_code_conflicts", text)
        self.assertIn("issues:create-issue", text)
        self.assertIn("no new issue-creation mechanism", text)

    def test_phase5_and_the_run_report_name_a_missing_saved_file_and_rerun_its_phase(self):
        text = " ".join(PLAN.read_text(encoding="utf-8").split())
        phase3 = text[text.index("## Phase 3") : text.index("## Phase 4")]
        self.assertIn(
            "If `personas.json` or `journeys.json` is absent, name the missing file and re-run the journeys "
            "discovery, with `--run <run_id>`, before going on: never rebuild a contract from a subagent's summary",
            phase3,
        )
        report = text[text.index("9. **Run report.**") : text.index("## Rules")]
        self.assertIn(
            "If `stack.json`, `docs.json` or `topology.json` is absent, name the missing file and re-run its "
            "phase (Phase 1, 2 or 3), with `--run <run_id>`, before invoking the report: never rebuild a contract "
            "from a summary",
            report,
        )


if __name__ == "__main__":
    unittest.main()

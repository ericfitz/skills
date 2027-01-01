# tests/test_resilience_check.py
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

import resilience_fixtures as fixtures
import runfiles
from depscanlib.report import build_scan
from resilience_run import ref_world, remove_scan_root
from resilience_run import world as run_world
from resiliencelib.check import ScanRootMissing, check_contract, check_documents, resolve_citation
from resiliencelib.evidence import _split as evidence_split
from resiliencelib.evidence import build_worklist
from resiliencelib.modes import load_modes
from runfiles_fixtures import plant

REPO = Path(__file__).resolve().parents[1]
MODES = load_modes()
PG = "service:postgres-primary"
NET = "network:postgres-5432"


def _remediation(path="internal/db/pool.go", line=41, new_file=False):
    return {
        "where": {"path": path, "line": line, "new_file": new_file},
        "action": "Add handling",
        "expected_signal": {"kind": "behavior", "description": "The failure is observed", "conventions": []},
    }


def _finding_for(item, status, handling, remediation):
    return {
        "id": item["id"],
        "dependency_id": item["dependency_id"],
        "dependency_name": item["dependency_name"],
        "category": item["category"],
        "failure_mode": item["failure_mode"],
        "proposed": False,
        "requirement": {
            "source": item["requirement"]["source"],
            "description": "d",
            "conditions": item["requirement"]["conditions"],
        },
        "handling": handling,
        "status": status,
        "confidence": "high",
        "remediation": remediation,
    }


class World:
    """Fixture repo, scan, worklist and the example contract, with one thing mutable per test."""

    def __init__(self, tmp, rust_only=False):
        self.root = fixtures.build_fixture(Path(tmp).resolve())
        synth = fixtures.synthesis(self.root)
        if rust_only:
            synth = fixtures.with_rust_only_service(synth)
        self.scan = build_scan(self.root)
        self.worklist = build_worklist(synth, self.scan, MODES)
        self.contract = fixtures.contract(self.root)
        if rust_only:
            queue = [i for i in self.worklist["items"] if i["dependency_id"] == "service:legacy-queue"]
            self.contract["findings"] += [_finding_for(i, "not_assessable", [], []) for i in queue]
            self.contract["coverage"]["sweep"]["swept"].append(
                {"dependency_id": "service:legacy-queue", "files": ["legacy/worker.rs"], "truncated": False}
            )

    def finding(self, finding_id):
        return next(f for f in self.contract["findings"] if f["id"] == finding_id)

    def check(self):
        return check_contract(self.contract, self.worklist, self.scan, self.root, MODES)


class Base(unittest.TestCase):
    rust_only = False

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.w = World(self._tmp.name, self.rust_only)

    def assert_rule(self, errors, rule, fragment=None):
        self.assertTrue(errors, "expected errors")
        for error in errors:
            self.assertEqual(error.split(": ")[1], rule, error)
        if fragment is not None:
            self.assertTrue(any(fragment in e for e in errors), (fragment, errors))

    def assert_has_rule(self, errors, rule, fragment=None):
        hits = [e for e in errors if e.split(": ")[1] == rule]
        self.assertTrue(hits, (rule, errors))
        if fragment is not None:
            self.assertTrue(any(fragment in e for e in hits), (fragment, hits))


class TestRules(Base):
    def test_a_recorded_synthesis_digest_is_a_schema_error(self):
        self.w.contract["inputs"]["synthesis_sha256"] = "0" * 64
        self.assert_rule(self.w.check(), "schema", "synthesis_sha256")

    def test_the_worked_example_passes(self):
        self.assertEqual(self.w.check(), [])

    def test_schema_error_returns_early(self):
        del self.w.contract["findings"][0]["status"]
        errors = self.w.check()
        self.assert_rule(errors, "schema", "status")
        self.assertTrue(all(e.startswith("$: ") for e in errors))

    def test_missing_finding(self):
        removed = self.w.contract["findings"].pop(0)
        self.assert_rule(self.w.check(), "completeness", removed["id"])

    def test_extra_finding_for_a_package(self):
        extra = copy.deepcopy(self.w.contract["findings"][0])
        extra["id"] = "package:left-pad/unavailable"
        extra["dependency_id"] = "package:left-pad"
        self.w.contract["findings"].append(extra)
        self.assert_rule(self.w.check(), "completeness", "package:left-pad/unavailable")

    def test_duplicate_finding(self):
        self.w.contract["findings"].append(copy.deepcopy(self.w.contract["findings"][0]))
        self.assert_rule(self.w.check(), "completeness", "duplicate")

    def test_requirement_source_must_match(self):
        self.w.finding(f"{NET}/high_latency")["requirement"]["source"] = "condition"
        self.assert_rule(self.w.check(), "completeness", f"{NET}/high_latency")

    def test_conditions_and_names_must_match(self):
        self.w.finding(f"{PG}/unavailable")["requirement"]["conditions"] = []
        self.w.finding(f"{PG}/error_response")["dependency_name"] = "mysql"
        self.w.finding(f"{PG}/high_latency")["category"] = "network"
        errors = self.w.check()
        self.assert_rule(errors, "completeness")
        self.assertEqual(len(errors), 3, errors)

    def test_proposed_mode_in_the_vocabulary(self):
        finding = self.w.finding(f"{PG}/replica_lag")
        finding["failure_mode"] = "unavailable"
        self.assert_has_rule(self.w.check(), "proposed", "unavailable")

    def test_proposed_needs_a_reason_and_a_worklist_dependency(self):
        finding = self.w.finding(f"{PG}/replica_lag")
        del finding["proposed_reason"]
        finding["dependency_id"] = "service:ghost"
        errors = self.w.check()
        self.assert_has_rule(errors, "proposed", "proposed_reason")
        self.assert_has_rule(errors, "proposed", "service:ghost")

    def test_unknown_mode_not_marked_proposed(self):
        finding = self.w.finding(f"{PG}/replica_lag")
        finding["proposed"] = False
        self.assert_has_rule(self.w.check(), "proposed", "replica_lag")

    def test_proposed_gap_is_valid_without_a_floor(self):
        finding = self.w.finding(f"{PG}/replica_lag")
        self.assertTrue(finding["proposed"] and finding["status"] == "gap")
        self.assertEqual(self.w.check(), [])

    def test_covered_without_evidence(self):
        finding = self.w.finding(f"{PG}/high_latency")
        finding["handling"] = []
        self.assert_rule(self.w.check(), "covered-needs-evidence", f"{PG}/high_latency")

    def test_partial_without_evidence(self):
        finding = self.w.finding(f"{PG}/error_response")
        finding["handling"] = []
        self.assert_rule(self.w.check(), "partial-needs-evidence", f"{PG}/error_response")

    def test_gap_with_handling(self):
        finding = self.w.finding(f"{NET}/unreachable")
        finding["handling"] = [{"kind": "log", "evidence": "internal/db/pool.go:47", "source": "scan"}]
        self.assert_rule(self.w.check(), "partial-needs-evidence", f"{NET}/unreachable")

    def test_gap_when_scanned_evidence_exists(self):
        finding = self.w.finding(f"{PG}/high_latency")
        finding.update(status="gap", handling=[], remediation=[_remediation()])
        self.assert_rule(self.w.check(), "gap-with-scanned-evidence", f"{PG}/high_latency")

    def test_gap_without_remediation(self):
        self.w.finding(f"{NET}/unreachable")["remediation"] = []
        self.assert_rule(self.w.check(), "remediation", f"{NET}/unreachable")

    def test_partial_without_remediation(self):
        self.w.finding(f"{PG}/error_response")["remediation"] = []
        self.assert_rule(self.w.check(), "remediation")

    def test_covered_with_remediation(self):
        self.w.finding(f"{PG}/high_latency")["remediation"] = [_remediation()]
        self.assert_rule(self.w.check(), "remediation", f"{PG}/high_latency")

    def test_llm_handling_needs_low_confidence_and_an_assumption(self):
        finding = self.w.finding(f"{NET}/high_latency")
        finding["confidence"] = "high"
        self.w.contract["assumptions"] = [
            a for a in self.w.contract["assumptions"] if finding["id"] not in a["finding_ids"]
        ]
        errors = self.w.check()
        self.assert_rule(errors, "llm-source")
        self.assertEqual(len(errors), 2, errors)

    def test_scan_source_must_match_a_scan_record(self):
        self.w.finding(f"{NET}/high_latency")["handling"][0]["source"] = "scan"
        self.assert_rule(self.w.check(), "scan-source", "internal/db/pool.go:50")

    def test_scan_source_kind_must_map_to_a_scan_key(self):
        handling = self.w.finding(f"{PG}/unavailable")["handling"][0]
        handling.update(kind="validation", evidence="internal/db/pool.go:47")
        self.assert_rule(self.w.check(), "scan-source", "validation")

    def test_scan_source_wrong_key_for_the_kind(self):
        self.w.finding(f"{PG}/unavailable")["handling"][2]["kind"] = "timeout"
        self.assert_rule(self.w.check(), "scan-source", "pool.go:47")

    def test_coverage_must_match_the_scan(self):
        self.w.contract["coverage"]["alarm_formats"] = ["terraform"]
        self.w.contract["inputs"]["scan"]["confidence"] = "high"
        errors = self.w.check()
        self.assert_rule(errors, "coverage")
        self.assertEqual(len(errors), 2, errors)

    def test_sweep_limits(self):
        sweep = self.w.contract["coverage"]["sweep"]["swept"]
        sweep[0]["files"] = ["internal/db/pool.go"] * 21
        self.assert_rule(self.w.check(), "coverage", "20")
        sweep.clear()
        self.assert_rule(self.w.check(), "coverage", NET)

    def test_sweep_total_limit(self):
        sweep = self.w.contract["coverage"]["sweep"]["swept"]
        sweep[0]["files"] = ["internal/db/pool.go"] * 20
        for n in range(10):
            sweep.append(
                {"dependency_id": f"service:extra{n}", "files": ["internal/db/pool.go"] * 20, "truncated": False}
            )
        self.assert_has_rule(self.w.check(), "coverage", "200")

    def test_a_dependency_swept_twice(self):
        sweep = self.w.contract["coverage"]["sweep"]["swept"]
        sweep.append(copy.deepcopy(sweep[0]))
        self.assert_rule(self.w.check(), "coverage", NET)

    def test_sweep_files_are_path_checked(self):
        for bad in ("../x.go", "/etc/passwd"):
            with self.subTest(bad):
                self.w.contract["coverage"]["sweep"]["swept"][0]["files"] = [bad]
                self.assert_rule(self.w.check(), "coverage", bad)

    def test_sweep_file_must_exist(self):
        self.w.contract["coverage"]["sweep"]["swept"][0]["files"] = ["internal/db/gone.go"]
        self.assert_rule(self.w.check(), "coverage", "gone.go")

    def test_doubtful_correlated_record_has_a_valid_form(self):
        finding = self.w.finding(f"{PG}/low_throughput")
        finding.update(
            handling=[
                {
                    "kind": "log",
                    "evidence": "internal/db/pool.go:47",
                    "source": "scan",
                    "description": "An error log in the pool; it may not concern throughput",
                }
            ],
            status="partial",
            confidence="low",
            remediation=[_remediation()],
        )
        self.w.contract["assumptions"].append(
            {
                "claim": "The pool.go:47 log is about throughput",
                "why_unconfirmed": "It reports an error, not a rate",
                "finding_ids": [finding["id"]],
            }
        )
        self.assertEqual(self.w.check(), [])


class TestRustOnly(Base):
    rust_only = True

    def queue_findings(self):
        return [f for f in self.w.contract["findings"] if f["dependency_id"] == "service:legacy-queue"]

    def test_the_rust_only_world_passes(self):
        self.assertEqual(self.w.check(), [])

    def test_rust_only_dependency_must_be_not_assessable(self):
        for f in self.queue_findings():
            f.update(status="gap", remediation=[_remediation("legacy/worker.rs", 3)])
        errors = self.w.check()
        self.assert_rule(errors, "not-assessable", "service:legacy-queue")
        self.assertEqual(len(errors), 4, errors)

    def test_not_assessable_not_forced_when_the_sweep_found_evidence(self):
        for f in self.queue_findings():
            f.update(
                status="partial",
                confidence="low",
                handling=[{"kind": "log", "evidence": "legacy/worker.rs:3", "source": "llm", "description": "x"}],
                remediation=[_remediation("legacy/worker.rs", 3)],
            )
        self.w.contract["assumptions"].append(
            {"claim": "c", "why_unconfirmed": "w", "finding_ids": [f["id"] for f in self.queue_findings()]}
        )
        errors = self.w.check()
        self.assertFalse([e for e in errors if ": not-assessable:" in e], errors)
        self.assertEqual(errors, [])


class TestNotAssessableElsewhere(Base):
    def test_not_assessable_in_a_scanned_language(self):
        finding = self.w.finding(f"{NET}/unreachable")
        finding.update(status="not_assessable", remediation=[])
        self.assert_rule(self.w.check(), "not-assessable", f"{NET}/unreachable")


class TestCitations(Base):
    def setUp(self):
        super().setUp()
        os.symlink("..", self.w.root / "linkdir")  # a directory link that leaves the repository
        os.symlink("internal", self.w.root / "insidedir")  # a safe one that stays inside

    def test_citations(self):
        root = self.w.root
        os.symlink("/etc/hosts", root / "escape.go")
        os.symlink(root / "internal" / "db" / "pool.go", root / "abslink.go")  # absolute, even though it stays inside
        cases = {
            "missing file": "internal/db/gone.go:1",
            "line zero": "internal/db/pool.go:0",
            "past the end": "internal/db/pool.go:56",
            "absolute": "/etc/passwd:1",
            "dotdot": "../x.go:1",
            "dotdot inside the repo": "internal/../cmd/api/main.go:1",
            "absolute symlink": "abslink.go:1",
            "no line number": "nolineno.go",
            "symlink outside": "escape.go:1",
            "symlinked directory": "linkdir/skills/x.go:1",
            "negative line": "internal/db/pool.go:-3",
            "empty": "",
        }
        for label, citation in cases.items():
            with self.subTest(label):
                self.assertIsNotNone(resolve_citation(root, citation))
                self.w.finding(f"{PG}/unavailable")["handling"][2]["evidence"] = citation
                errors = self.w.check()
                self.assert_has_rule(errors, "citation", repr(citation))
        self.assertIsNone(resolve_citation(root, "internal/db/pool.go:55"))
        self.assertIsNone(resolve_citation(root, "insidedir/db/pool.go:55"))

    def test_error_never_leaks_file_content(self):
        error = resolve_citation(self.w.root, "internal/db/pool.go:56")
        self.assertNotIn("promauto", error)

    def test_a_directory_and_a_nul_byte(self):
        self.assertIsNotNone(resolve_citation(self.w.root, "internal:1"))
        self.assertIsNotNone(resolve_citation(self.w.root, "internal/db/pool.go\x00:1"))

    def test_a_convention_citation_past_the_end(self):
        convention = self.w.finding(f"{PG}/error_response")["remediation"][0]["expected_signal"]["conventions"][0]
        convention["evidence"] = "internal/db/pool.go:99"
        self.assert_has_rule(self.w.check(), "citation", "pool.go:99")

    def test_where_new_file_false_on_a_missing_path(self):
        self.w.finding(f"{PG}/error_response")["remediation"][0]["where"]["path"] = "internal/db/gone.go"
        self.assert_rule(self.w.check(), "citation", "gone.go")

    def test_where_new_file_true_on_an_existing_path(self):
        where = self.w.finding(f"{NET}/unreachable")["remediation"][0]["where"]
        where["path"] = "internal/db/pool.go"
        self.assert_rule(self.w.check(), "citation", "pool.go")

    def test_where_line_past_the_end(self):
        self.w.finding(f"{PG}/error_response")["remediation"][0]["where"]["line"] = 999
        self.assert_rule(self.w.check(), "citation", "999")

    def test_where_new_file_path_is_still_confined(self):
        for bad in ("../new.go", "/tmp/new.go", "linkdir/new.go"):
            with self.subTest(bad):
                where = self.w.finding(f"{NET}/unreachable")["remediation"][0]["where"]
                where["path"] = bad
                self.assert_rule(self.w.check(), "citation", bad)


def _only_rule_four(w):
    """Remove the skipped-language condition so only the empty-sweep rule can apply."""
    w.worklist["coverage"]["skipped"] = []
    w.contract["coverage"]["skipped"] = []


class TestFixWave(Base):
    GAPS: ClassVar[list[str]] = [f"{NET}/unreachable", f"{NET}/unresolvable", f"{NET}/low_throughput"]

    def low_rule(self, errors):
        return [e for e in errors if ": low-confidence-gap:" in e]

    def test_gap_on_config_only_evidence_in_a_skipped_repo_needs_low_confidence_and_an_assumption(self):
        self.assertEqual(self.low_rule(self.w.check()), [])
        for fid in self.GAPS:
            self.w.finding(fid)["confidence"] = "high"
        errors = self.low_rule(self.w.check())
        self.assertEqual(len(errors), 3, errors)
        self.assertTrue(all("confidence low" in e and "skipped a language" in e for e in errors), errors)
        for fid in self.GAPS:
            self.w.finding(fid)["confidence"] = "low"
        self.w.contract["assumptions"] = [
            a for a in self.w.contract["assumptions"] if self.GAPS[0] not in a["finding_ids"]
        ]
        errors = self.low_rule(self.w.check())
        self.assertEqual(len(errors), 3, errors)
        self.assertTrue(all("assumption" in e for e in errors), errors)

    def test_gap_is_unconstrained_when_nothing_was_skipped(self):
        _only_rule_four(self.w)
        for fid in self.GAPS:
            self.w.finding(fid)["confidence"] = "high"
        self.assertEqual(self.low_rule(self.w.check()), [])

    def test_gap_after_a_sweep_of_zero_files_needs_low_confidence_and_an_assumption(self):
        _only_rule_four(self.w)
        self.w.contract["coverage"]["sweep"]["swept"][0]["files"] = []
        for fid in self.GAPS:
            self.w.finding(fid)["confidence"] = "high"
        errors = self.low_rule(self.w.check())
        self.assertEqual(len(errors), 3, errors)
        self.assertTrue(all("zero files" in e and "confidence low" in e for e in errors), errors)
        for fid in self.GAPS:
            self.w.finding(fid)["confidence"] = "low"
        self.assertEqual(self.low_rule(self.w.check()), [])

    def test_a_swept_gap_with_files_stays_high_confidence_when_nothing_was_skipped(self):
        _only_rule_four(self.w)
        for fid in self.GAPS:
            self.w.finding(fid)["confidence"] = "high"
        self.assertEqual(self.w.check(), [])

    def test_a_non_first_party_scan_record_cannot_be_cited_as_scan(self):
        root = self.w.root
        (root / "tests").mkdir()
        (root / "tests" / "test_pool.go").write_text("package db\n" * 10, encoding="utf-8")
        record = {"kind": "log", "call": "slog.Error", "file": "tests/test_pool.go", "line": 5, "path_class": "test"}
        self.w.scan["findings"]["instrumentation_calls"].append(record)
        handling = self.w.finding(f"{PG}/unavailable")["handling"][2]
        handling.update(kind="log", evidence="tests/test_pool.go:5", source="scan")
        self.assert_rule(self.w.check(), "scan-source", "tests/test_pool.go:5")
        record["path_class"] = "first-party"
        self.assert_rule(self.w.check(), "scan-source", "did not correlate")
        self.w.contract["assumptions"].append(
            {"claim": "the helper wraps it", "why_unconfirmed": "not traced", "finding_ids": [f"{PG}/unavailable"]}
        )
        self.assertEqual(self.w.check(), [])


class TestFixWaveRustOnly(Base):
    rust_only = True

    def test_not_assessable_is_rejected_when_floor_evidence_is_true(self):
        item = next(i for i in self.w.worklist["items"] if i["id"] == "service:legacy-queue/unavailable")
        self.assertEqual(self.w.check(), [])
        item["floor_evidence"] = True
        errors = self.w.check()
        self.assert_rule(errors, "not-assessable", "service:legacy-queue/unavailable")
        self.assertIn("correlated evidence", errors[0])


class TestLineNumbers(Base):
    BAD: ClassVar[dict[str, str]] = {
        "5000 digits": "internal/db/pool.go:" + "9" * 5000,
        "ten digits": "internal/db/pool.go:1234567890",
        "unicode digit": "internal/db/pool.go:\u0664\u0667",
        "trailing newline": "internal/db/pool.go:47\n",
        "newline in the middle": "internal/db/pool.go\n:47",
    }

    def test_resolve_citation_rejects_them(self):
        for label, citation in self.BAD.items():
            with self.subTest(label):
                self.assertIn("is not path:line", resolve_citation(self.w.root, citation) or "")

    def test_the_checker_names_the_finding(self):
        for label, citation in self.BAD.items():
            with self.subTest(label):
                self.w.finding(f"{PG}/unavailable")["handling"][2]["evidence"] = citation
                errors = self.w.check()
                self.assert_has_rule(errors, "citation")
                self.assertTrue(any(e.startswith(f"{PG}/unavailable: citation:") for e in errors), errors)

    def test_the_worklist_split_does_not_accept_them(self):
        for label, citation in self.BAD.items():
            with self.subTest(label):
                self.assertEqual(evidence_split(citation), (citation, None))
        self.assertEqual(evidence_split("a/b.go:47"), ("a/b.go", 47))

    def test_cli_exits_1_naming_the_finding(self):
        self.w.finding(f"{PG}/unavailable")["handling"][2]["evidence"] = self.BAD["5000 digits"]
        run = run_world(Path(self._tmp.name) / "cli")
        run.claim(self.w.contract)
        proc = run.check()
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn(f"{PG}/unavailable: citation:", proc.stdout)


class TestCli(unittest.TestCase):
    """The script checks the run's draft or sealed contract against the run's own inputs (#156)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.run = run_world(self.tmp)
        self.contract = self.run.contract()
        self.scan = json.loads(self.run.sealed("depscan.json").read_text(encoding="utf-8"))

    def run_cli(self, contract=None, scan=None, raw=None):
        if scan is not None:
            self.run.replace("depscan.json", scan)
        draft = self.run.draft("resilience.json")
        draft.unlink(missing_ok=True)
        if raw is not None:
            runfiles.claim_draft(self.run.run, "resilience.json").write_bytes(raw)
        else:
            self.run.claim(contract or self.contract)
        return self.run.check()

    def test_valid_exits_0_and_seals(self):
        proc = self.run_cli()
        self.assertEqual((proc.returncode, proc.stderr), (0, ""), proc.stdout)
        self.assertEqual(proc.stdout.strip(), str(self.run.sealed("resilience.json")))

    def test_seals_the_bytes_it_validated(self):
        import resilience_check

        self.run_cli()
        sealed = self.run.sealed("resilience.json")
        plant(self.run.run, "resilience.json", None)
        draft = runfiles.claim_draft(self.run.run, "resilience.json")
        validated = json.dumps({**self.contract, "run_id": self.run.run_id})
        draft.write_text(validated, encoding="utf-8")
        real = resilience_check.check_documents

        def check_then_swap(*args, **kwargs):
            found = real(*args, **kwargs)
            self.assertEqual(found, [])
            draft.write_text(json.dumps({"run_id": self.run.run_id, "swapped": True}), encoding="utf-8")
            return found

        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(self.run.cwd)
        with mock.patch.object(resilience_check, "check_documents", check_then_swap):
            self.assertEqual(resilience_check.main(["--run", self.run.run_id]), 0)
        self.assertEqual(sealed.read_text(encoding="utf-8"), validated)
        self.assertFalse(draft.exists())

    def test_a_revision_is_checked_before_the_stored_contract(self):
        self.run_cli()
        stored = runfiles.read_sealed_bytes(self.run.run, "resilience.json")
        draft = runfiles.revise(self.run.run, "resilience.json")
        document = json.loads(draft.read_text(encoding="utf-8"))
        del document["findings"][0]["status"]
        draft.write_text(json.dumps(document), encoding="utf-8")
        proc = self.run.check()
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("status", proc.stdout)
        self.assertEqual(runfiles.read_sealed_bytes(self.run.run, "resilience.json"), stored)
        self.assertTrue(draft.is_file())

    def test_an_identical_leftover_draft_is_not_refused_on_a_changed_tree(self):
        self.run_cli()
        (self.run.run.scan_root / "added.txt").write_text("x\n", encoding="utf-8")
        draft = runfiles.revise(self.run.run, "resilience.json")
        proc = self.run.check()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(draft.exists())

    def test_invalid_exits_1_with_one_error_per_line_and_stays_a_draft(self):
        self.contract["findings"].pop(0)
        self.contract["findings"][0]["handling"] = []
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 1, proc.stderr)
        lines = proc.stdout.splitlines()
        self.assertGreaterEqual(len(lines), 2)
        for line in lines:
            self.assertRegex(line, r"^\S+: [a-z-]+: ")
        self.assertTrue(self.run.draft("resilience.json").is_file())
        self.assertFalse(self.run.sealed("resilience.json").exists())

    def test_schema_error_exits_1(self):
        del self.contract["findings"][0]["status"]
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("$: schema:", proc.stdout)

    def test_missing_scan_root_exits_2(self):
        self.run = ref_world(self.run)
        remove_scan_root(self.run)
        proc = self.run_cli(contract={**self.run.contract(), "ref": self.run.run.ref})
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertIn("depscan.py --run", json.loads(proc.stderr)["error"])

    def test_unreadable_contract_exits_2(self):
        proc = self.run_cli(raw=b"{not json")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not valid JSON", json.loads(proc.stderr)["error"])

    def test_non_utf8_contract_exits_2(self):
        proc = self.run_cli(raw=b"\xff\xfe")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unreadable", json.loads(proc.stderr)["error"])

    def test_failed_worklist_build_exits_2(self):
        scan = copy.deepcopy(self.scan)
        del scan["findings"]["alarm_defs"]
        proc = self.run_cli(None, scan)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("re-run depscan.py", json.loads(proc.stderr)["error"])

    def test_a_contract_that_is_not_an_object_exits_2_not_a_traceback(self):
        proc = self.run_cli(raw=b"[]")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("not a JSON object", json.loads(proc.stderr)["error"])
        self.assertNotIn("Traceback", proc.stderr)


class TestIssue130(Base):
    """Checker hardening from issue 130: Findings 10, 14, 15 and 16."""

    def test_header_must_match_the_worklist(self):
        for key, bad in (
            ("target", "/somewhere/else"),
            ("ref", {"name": "main", "commit": "deadbeef"}),
            ("contract_version", "9.9.9"),
        ):
            with self.subTest(key):
                good = self.w.contract.get(key)
                self.w.contract[key] = bad
                self.assert_rule(self.w.check(), "header", key)
                self.w.contract[key] = good
        self.assertEqual(self.w.check(), [])

    def test_a_proposed_finding_id_may_not_be_a_worklist_item_id(self):
        proposed = self.w.finding(f"{PG}/replica_lag")
        proposed["id"] = f"{PG}/unavailable"
        self.assert_has_rule(self.w.check(), "completeness", f"{PG}/unavailable: completeness: duplicate")

    def test_proposed_finding_ids_must_be_unique(self):
        self.w.contract["findings"].append(copy.deepcopy(self.w.finding(f"{PG}/replica_lag")))
        self.assert_rule(self.w.check(), "completeness", f"{PG}/replica_lag")

    def test_new_file_with_a_line_is_rejected(self):
        where = self.w.finding(f"{NET}/unreachable")["remediation"][0]["where"]
        self.assertTrue(where["new_file"])
        where["line"] = 999999
        self.assert_rule(self.w.check(), "citation", "new_file is true, so line must be null")

    def test_scan_citation_must_match_the_record_kind(self):
        handling = self.w.finding(f"{PG}/low_throughput")["handling"][0]
        self.assertEqual((handling["kind"], handling["evidence"]), ("metric", "internal/db/pool.go:20"))
        handling["kind"] = "log"
        self.assert_rule(self.w.check(), "scan-source", "matches no log scan record")

    def _uncorrelated_record(self):
        (self.w.root / "internal" / "other.go").write_text("package db\n" * 10, encoding="utf-8")
        self.w.scan["findings"]["instrumentation_calls"].append(
            {
                "kind": "metric",
                "call": "m.Inc",
                "file": "internal/other.go",
                "line": 3,
                "path_class": "first-party",
            }
        )
        finding = self.w.finding(f"{PG}/error_response")
        finding["handling"].append({"kind": "metric", "evidence": "internal/other.go:3", "source": "scan"})
        return finding

    def test_uncorrelated_scan_record_needs_an_assumption(self):
        finding = self._uncorrelated_record()
        self.assert_rule(self.w.check(), "scan-source", "did not correlate")
        self.w.contract["assumptions"].append(
            {"claim": "other.go wraps the pool", "why_unconfirmed": "import not traced", "finding_ids": [finding["id"]]}
        )
        self.assertEqual(self.w.check(), [])


def _open_path(kind, line):
    """A path as errorpaths.py lists it, ending at pool.go's `line`."""
    return {"id": f"{PG}/{kind}:internal/db/pool.go:{line}", "kind": kind, "through": [],
            "steps": ["internal/db/pool.go:47", f"internal/db/pool.go:{line}"]}  # fmt: skip


FOLLOWED = [
    {
        "dependency_id": PG,
        "packages": ["pgx"],
        "groups": [{"calls": 3, "paths": [], "rest": "caught", "reason": None}],
        "paths": [_open_path("ignored", 41), _open_path("stops", 42), _open_path("top", 43), _open_path("handler", 44)],
    }
]


class TestErrorPaths(Base):
    """The contract's `errors` against errorpaths.py's list, and the model's verdicts."""

    def setUp(self):
        super().setUp()
        verdicts = (
            ("ignored", None, "internal/db/pool.go:41", None),
            ("uncaught", None, "internal/db/pool.go:42", "process"),
            ("not_determined", "unseen-handler", None, None),
            ("caught", None, "internal/db/pool.go:44", None),
        )
        entry = copy.deepcopy(FOLLOWED[0])
        for path, verdict in zip(entry["paths"], verdicts, strict=True):
            path.update(zip(("result", "reason", "cite", "stops"), verdict, strict=True))
        self.w.contract["errors"] = [entry]

    def check(self, followed=FOLLOWED):
        return check_contract(self.w.contract, self.w.worklist, self.w.scan, self.w.root, MODES, followed)

    def test_the_list_with_a_verdict_per_path_passes(self):
        self.assertEqual(self.check(), [])

    def test_wrong_claims_are_refused(self):
        def path(number, **changes):
            return lambda e: e["errors"][0]["paths"][number].update(changes)

        def entry(**changes):
            return lambda e: e["errors"][0].update(changes)

        ignored, stops, top, handler = (p["id"] for p in FOLLOWED[0]["paths"])
        cases = {
            "no errors": (lambda e: e.pop("errors"), "errors is required"),
            "another dependency": (entry(dependency_id="service:ghost"), "these, once each"),
            "a dependency twice": (lambda e: e["errors"].append(e["errors"][0]), "these, once each"),
            "packages": (entry(packages=["other"]), f"{PG}: errors: packages differs"),
            "counted elsewhere": (entry(counted_at=[PG]), f"{PG}: errors: counted_at differs"),
            "groups": (entry(groups=[]), f"{PG}: errors: groups differs"),
            "a path left out": (lambda e: e["errors"][0]["paths"].pop(), f"{PG}: errors: the paths must be"),
            "kind": (path(2, kind="stops"), f"{top}: errors: kind differs"),
            "through": (path(2, through=["callback"]), f"{top}: errors: through differs"),
            "steps": (path(2, steps=["internal/db/pool.go:43"]), f"{top}: errors: steps differs"),
            "no verdict": (lambda e: e["errors"][0]["paths"][0].pop("result"), "missing required property 'result'"),
            "an unknown result": (path(2, result="handled"), "not in enum"),
            "an unknown reason": (path(2, reason="unsure"), "not in enum"),
            "no reason": (path(2, reason=None), f"{top}: errors: not_determined needs a reason"),
            "a reason too many": (path(0, reason="unseen-handler"), f"{ignored}: errors: not_determined needs"),
            "uncaught without stops": (path(1, stops=None), f"{stops}: errors: uncaught needs stops"),
            "stops too many": (path(0, stops="request"), f"{ignored}: errors: uncaught needs stops"),
            "no cite": (path(0, cite=None), f"{ignored}: errors: ignored needs a cite"),
            "a cite of no line": (path(1, cite="internal/db/pool.go:999"), f"{stops}: citation:"),
            "dropped, cited elsewhere": (path(0, cite="internal/db/pool.go:47"), f"{ignored}: errors: a path of kind"),
            "dropped called uncaught": (
                path(0, result="uncaught"),
                f"{ignored}: errors: a path of kind ignored cannot",
            ),
            "stopping called ignored": (path(1, result="ignored"), f"{stops}: errors: a path of kind stops cannot"),
            "no error, but not a drop": (path(2, reason="not-an-error"), f"{top}: errors: not-an-error is for"),
            "no error, no cite": (
                path(0, result="not_determined", reason="not-an-error", cite=None),
                f"{ignored}: errors: not-an-error needs a cite",
            ),
            "a handler called uncaught": (path(3, result="uncaught"), f"{handler}: errors: a path of kind handler"),
            "a handler called ignored": (path(3, result="ignored"), f"{handler}: errors: a path of kind handler"),
            "some types, but no handler": (path(2, reason="some-error-types"), f"{top}: errors: some-error-types is"),
            "some types, no cite": (
                path(3, result="not_determined", reason="some-error-types", cite=None),
                f"{handler}: errors: some-error-types needs a cite",
            ),
            "some types, cited elsewhere": (
                path(3, result="not_determined", reason="some-error-types", cite="internal/db/pool.go:47"),
                f"{handler}: errors: a path of kind",
            ),
            "stopping, cited elsewhere": (path(1, cite="internal/db/pool.go:47"), f"{stops}: errors: a path of kind"),
        }
        good = self.w.contract
        for label, (change, expected) in cases.items():
            with self.subTest(label):
                self.w.contract = copy.deepcopy(good)
                change(self.w.contract)
                errors = self.check()
                self.assertTrue(any(expected in e for e in errors), (expected, errors))

    def test_a_handler_may_be_left_not_determined(self):
        path = self.w.contract["errors"][0]["paths"][3]
        path.update(cite="internal/db/pool.go:47")  # caught elsewhere: by a helper, or by a caller not listed
        self.assertEqual(self.check(), [])
        path.update(cite="internal/db/pool.go:44")
        path.update(result="not_determined", reason="some-error-types")
        self.assertEqual(self.check(), [])

    def test_a_run_without_a_graph_takes_no_errors(self):
        self.assertIn("the run has no call graph", self.check(None)[0])
        old = check_contract(self.w.contract, self.w.worklist, self.w.scan, self.w.root, MODES, None, old_graph=True)
        self.assertIn("of an earlier version", old[0])


class TestCheckDocuments(Base):
    def test_matches_the_worklist_and_contract_chain(self):
        synth = fixtures.synthesis(self.w.root)
        self.assertEqual(
            check_documents(self.w.contract, synth, self.w.scan, MODES, scan_root=self.w.root),
            self.w.check(),
        )

    def test_missing_scan_root_raises(self):
        synth = fixtures.synthesis(self.w.root)
        with self.assertRaises(ScanRootMissing):
            check_documents(self.w.contract, synth, self.w.scan, MODES, scan_root=self.w.root / "gone")


if __name__ == "__main__":
    unittest.main()

# tests/test_resilience_evidence.py
import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

import resilience_fixtures as fixtures
from depscanlib.report import build_scan
from repobuilder import build_repo
from resiliencelib.evidence import (
    SWEEP_FILES_PER_DEPENDENCY,
    PLATFORM_KINDS,
    SWEEP_FILES_TOTAL,
    EvidenceError,
    build_worklist,
    call_site_files,
)
from resiliencelib.modes import load_modes

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "discover" / "scripts" / "resilience_evidence.py"
MODES = load_modes()

EIGHT = {
    "service:postgres-primary/unavailable",
    "service:postgres-primary/error_response",
    "service:postgres-primary/high_latency",
    "service:postgres-primary/low_throughput",
    "network:postgres-5432/high_latency",
    "network:postgres-5432/low_throughput",
    "network:postgres-5432/unreachable",
    "network:postgres-5432/unresolvable",
}


def _world(tmp):
    root = fixtures.build_fixture(Path(tmp).resolve())
    return root, fixtures.synthesis(root), build_scan(root)


def _items(worklist):
    return {i["id"]: i for i in worklist["items"]}


def _service(doc):
    return doc["inventory"]["categories"]["service"]["dependencies"][0]


class TestWorklist(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root, self.synth, self.scan = _world(self._tmp.name)

    def worklist(self, synth=None, scan=None, exposure=None):
        return build_worklist(synth or self.synth, scan or self.scan, MODES, exposure)

    def test_inputs_carry_the_synthesis_digest_only_when_given(self):
        self.assertNotIn("synthesis_sha256", self.worklist()["inputs"])
        w = build_worklist(self.synth, self.scan, MODES, synthesis_sha256="ab" * 32)
        self.assertEqual(w["inputs"]["synthesis_sha256"], "ab" * 32)

    def test_constants(self):
        self.assertEqual((SWEEP_FILES_PER_DEPENDENCY, SWEEP_FILES_TOTAL), (20, 200))

    def test_one_item_per_dependency_and_applicable_mode(self):
        w = self.worklist()
        self.assertEqual({i["id"] for i in w["items"]}, EIGHT)
        self.assertEqual(w["sweep_limits"], {"per_dependency": 20, "total": 200})
        self.assertEqual(w["target"], self.synth["target"])
        self.assertEqual(w["scan_root"], self.scan["scan_root"])
        self.assertIsNone(w["ref"])

    def test_packages_and_build_dependencies_are_counted_not_listed(self):
        w = self.worklist()
        self.assertEqual(w["coverage"]["excluded"], {"package": 4, "build": 0, "not_applicable": 0})
        synth = copy.deepcopy(self.synth)
        svc = copy.deepcopy(_service(synth))
        svc.update(id="service:ci-runner", name="ci-runner", lifecycle="build")
        synth["inventory"]["categories"]["service"]["dependencies"].append(svc)
        synth["inventory"]["categories"]["platform"] = {
            "status": "discovered",
            "dependencies": [
                {
                    "id": "platform:go-1.22",
                    "name": "go 1.22",
                    "lifecycle": "run",
                    "evidence": ["go.mod"],
                    "related_ids": [],
                    "resilience": {},
                    "details": {"kind": "runtime-version"},
                }
            ],
        }
        w = self.worklist(synth)
        self.assertEqual(w["coverage"]["excluded"], {"package": 4, "build": 1, "not_applicable": 1})
        self.assertEqual({i["id"] for i in w["items"]}, EIGHT)

    def test_same_file_first_party_records_correlate(self):
        item = _items(self.worklist())["service:postgres-primary/high_latency"]
        self.assertIn(
            {"key": "resilience_calls", "kind": "timeout", "file": "internal/db/pool.go", "line": 44}, item["scanned"]
        )
        self.assertTrue(item["floor_evidence"])
        self.assertFalse(item["needs_sweep"])

    def test_only_first_party_records_correlate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_repo(tmp, {"tests/db_test.go": 'package db\nfunc f() { slog.Error("x") }\n'})
            root = Path(root).resolve()
            synth = fixtures.synthesis(root)
            svc = _service(synth)
            svc["evidence"] = ["tests/db_test.go:2"]
            svc["resilience"].update(timeout=None, health_check=None)
            svc["details"]["used_by"] = []
            synth["health"] = []
            w = build_worklist(synth, build_scan(root), MODES)
            item = _items(w)["service:postgres-primary/error_response"]
            self.assertEqual(item["scanned"], [])
            self.assertFalse(item["floor_evidence"])
            self.assertTrue(item["needs_sweep"])

    def test_alarm_correlates_by_name(self):
        scan = copy.deepcopy(self.scan)
        scan["findings"]["alarm_defs"].append(
            {
                "kind": "alarm",
                "format": "terraform",
                "name": "QueueDepth",
                "file": "infra/alarms.tf",
                "line": 1,
                "path_class": "first-party",
            }
        )
        w = self.worklist(scan=scan)
        keys = {(r["kind"], r["file"], r["line"]) for r in _items(w)["service:postgres-primary/unavailable"]["scanned"]}
        self.assertIn(("alarm", "k8s/rules.yaml", 9), keys)
        self.assertIn(("alarm", "infra/alarms.tf", 1), keys)
        self.assertEqual([r["name"] for r in w["uncorrelated"]["alarm_defs"]], ["QueueDepth"])
        self.assertEqual(w["uncorrelated"]["health_checks"][0]["component"], "redis")

    def test_compose_health_check_correlates_by_block(self):
        w = self.worklist()
        items = _items(w)
        unavailable = items["service:postgres-primary/unavailable"]
        self.assertIn(
            {"key": "health_checks", "kind": "health_check", "file": "docker-compose.yml", "line": 19},
            unavailable["scanned"],
        )
        # the postgres block's check does not lift the floor of the other modes
        no_hc = copy.deepcopy(self.scan)
        no_hc["findings"] = {**no_hc["findings"], "alarm_defs": [], "instrumentation_calls": [], "resilience_calls": []}
        only = _items(self.worklist(scan=no_hc))
        self.assertTrue(only["service:postgres-primary/unavailable"]["floor_evidence"])
        self.assertFalse(only["service:postgres-primary/error_response"]["floor_evidence"])
        self.assertFalse(only["service:postgres-primary/high_latency"]["floor_evidence"])

    def test_health_check_alone_lifts_only_unavailable(self):
        synth = fixtures.with_compose_only_service(self.synth)
        items = _items(self.worklist(synth))
        self.assertTrue(items["service:redis-cache/unavailable"]["floor_evidence"])
        for mode in ("error_response", "high_latency", "low_throughput"):
            item = items[f"service:redis-cache/{mode}"]
            self.assertFalse(item["floor_evidence"], mode)
            self.assertTrue(item["needs_sweep"], mode)
        self.assertEqual(
            [r["kind"] for r in items["service:redis-cache/unavailable"]["scanned"]],
            ["health_check"],
        )

    def test_requirement_source(self):
        items = _items(self.worklist())
        high = items["service:postgres-primary/high_latency"]["requirement"]
        self.assertEqual(high["source"], "condition")
        self.assertEqual(
            high["conditions"],
            [
                {"anchor_id": "component:api", "kind": "upstream_health", "subject_id": "service:postgres-primary"},
                {"anchor_id": "service:postgres-primary", "kind": "bound", "subject_id": "service:postgres-primary"},
            ],
        )
        unreachable = items["network:postgres-5432/unreachable"]["requirement"]
        self.assertEqual(unreachable["source"], "condition")
        self.assertEqual([c["kind"] for c in unreachable["conditions"]], ["presence"])
        latency = items["network:postgres-5432/high_latency"]["requirement"]
        self.assertEqual(latency["source"], "baseline")
        self.assertEqual(latency["baseline"], "a bounded wait")
        self.assertEqual(latency["conditions"], [])

    def test_rust_only_dependency_is_unscanned(self):
        items = _items(self.worklist(fixtures.with_rust_only_service(self.synth)))
        legacy = [i for i in items.values() if i["dependency_id"] == "service:legacy-queue"]
        self.assertEqual(len(legacy), 4)
        for item in legacy:
            self.assertTrue(item["unscanned_language"])
            self.assertEqual(item["languages"], {"scanned": [], "skipped": ["rust"]})

    def test_mixed_language_dependency_is_not_unscanned(self):
        synth = fixtures.with_rust_only_service(self.synth)
        synth["inventory"]["categories"]["service"]["dependencies"][-1]["evidence"].append("internal/db/pool.go:41")
        item = _items(self.worklist(synth))["service:legacy-queue/unavailable"]
        self.assertFalse(item["unscanned_language"])
        self.assertEqual(item["languages"], {"scanned": ["go"], "skipped": ["rust"]})

    def test_config_only_sites_are_not_unscanned(self):
        item = _items(self.worklist())["network:postgres-5432/unreachable"]
        self.assertEqual(item["sites"], ["docker-compose.yml"])
        self.assertFalse(item["unscanned_language"])
        self.assertEqual(item["languages"], {"scanned": [], "skipped": []})

    def test_coverage_block(self):
        w = self.worklist()
        cov = w["coverage"]
        self.assertEqual(cov["skipped"], self.scan["coverage"]["skipped"])
        self.assertEqual(cov["alarm_formats"], self.scan["coverage"]["alarm_formats"])
        self.assertEqual(cov["sweep"], {"per_dependency_limit": 20, "total_limit": 200, "swept": []})
        self.assertEqual(cov["categories"]["service"], {"status": "discovered", "confidence": "partial"})
        for absent in ("config", "platform", "security"):
            self.assertEqual(cov["categories"][absent], {"status": "not-run", "confidence": None})
        self.assertEqual(
            w["inputs"],
            {
                "synthesis_contract_version": "1.1.0",
                "scan": {"scan_version": "1.4.0", "confidence": self.scan["coverage"]["confidence"]},
                "exposure": False,
            },
        )
        failed = copy.deepcopy(self.synth)
        failed["inventory"]["categories"]["service"] = {"status": "failed", "dependencies": []}
        w = self.worklist(failed)
        self.assertEqual(w["coverage"]["categories"]["service"]["status"], "failed")
        self.assertEqual({i["dependency_id"] for i in w["items"]}, {"network:postgres-5432"})

    def test_journeys_only_with_exposure(self):
        self.assertTrue(all(i["journeys"] == [] for i in self.worklist()["items"]))
        exposure = copy.deepcopy(self.synth)
        bound = exposure["health"][1]["conditions"][1]
        bound["required_for"] = ["component:api", "journey:checkout"]
        w = self.worklist(exposure=exposure)
        self.assertTrue(w["inputs"]["exposure"])
        for item in w["items"]:
            expected = ["journey:checkout"] if item["dependency_id"] == "service:postgres-primary" else []
            self.assertEqual(item["journeys"], expected, item["id"])

    def test_stale_exposure_is_rejected_but_journey_ids_are_not_a_difference(self):
        exposure = copy.deepcopy(self.synth)
        exposure["health"][1]["conditions"][1]["required_for"].append("journey:checkout")
        self.worklist(exposure=exposure)  # an enriched copy of this very synthesis is accepted
        stale = copy.deepcopy(exposure)
        stale["health"][0]["conditions"][0]["evidence"] = ["app/changed_after_enrich.py:1"]
        with self.assertRaisesRegex(EvidenceError, "stale"):
            self.worklist(exposure=stale)

    def test_output_is_deterministic(self):
        a = json.dumps(self.worklist(), sort_keys=True)
        b = json.dumps(self.worklist(), sort_keys=True)
        self.assertEqual(a, b)

    def test_unknown_category_status_is_rejected(self):
        synth = copy.deepcopy(self.synth)
        synth["inventory"]["categories"]["service"]["status"] = "bogus"
        with self.assertRaises(EvidenceError):
            self.worklist(synth)

    def test_call_site_files(self):
        dep = _service(self.synth)
        files = call_site_files(dep, self.synth["health"])
        self.assertEqual(files, ["cmd/api/main.go", "docker-compose.yml", "internal/db/pool.go"])


class TestStaleAndMismatch(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root, self.synth, self.scan = _world(self._tmp.name)

    def test_stale_index_raises(self):
        del self.scan["findings"]["alarm_defs"]
        with self.assertRaisesRegex(EvidenceError, "predates.*depscan.py"):
            build_worklist(self.synth, self.scan, MODES)

    def test_scan_without_alarm_formats_is_stale(self):
        del self.scan["coverage"]["alarm_formats"]
        with self.assertRaisesRegex(EvidenceError, "predates"):
            build_worklist(self.synth, self.scan, MODES)


class TestCli(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.root, self.synth, self.scan = _world(self.tmp / "repo")

    def run_cli(self, synth=None, scan=None, *extra, synth_path=None):
        sp = synth_path or self.tmp / "synthesis.json"
        dp = self.tmp / "depscan.json"
        if synth_path is None:
            sp.write_text(json.dumps(synth or self.synth))
        dp.write_text(json.dumps(scan or self.scan))
        return subprocess.run([sys.executable, str(SCRIPT), str(sp), str(dp), *extra], capture_output=True, text=True)

    def assert_error(self, proc, *fragments):
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "")
        message = json.loads(proc.stderr)["error"]
        for fragment in fragments:
            self.assertIn(fragment, message)

    def test_cli_emits_the_worklist(self):
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual({i["id"] for i in out["items"]}, EIGHT)
        self.assertEqual(proc.stdout, self.run_cli().stdout)

    def test_cli_records_the_sha256_of_the_synthesis_file_bytes(self):
        sp = self.tmp / "synthesis-crlf.json"
        sp.write_bytes(json.dumps(self.synth, indent=3).encode() + b"\r\n")
        first = self.run_cli(synth_path=sp)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(
            json.loads(first.stdout)["inputs"]["synthesis_sha256"], hashlib.sha256(sp.read_bytes()).hexdigest()
        )
        self.assertEqual(first.stdout, self.run_cli(synth_path=sp).stdout)

    def test_stale_index_exits_2(self):
        scan = copy.deepcopy(self.scan)
        del scan["findings"]["alarm_defs"]
        self.assert_error(self.run_cli(scan=scan), "predates", "depscan.py")

    def test_target_mismatch_exits_2(self):
        synth = copy.deepcopy(self.synth)
        synth["target"] = "/somewhere/else"
        self.assert_error(self.run_cli(synth), "target")

    def test_ref_mismatch_exits_2(self):
        synth = copy.deepcopy(self.synth)
        synth["ref"] = {"name": "main", "commit": "abc"}
        self.assert_error(self.run_cli(synth), "ref")

    def test_exposure_for_another_target_exits_2(self):
        exposure = copy.deepcopy(self.synth)
        exposure["target"] = "/somewhere/else"
        path = self.tmp / "exposure.json"
        path.write_text(json.dumps(exposure))
        self.assert_error(self.run_cli(None, None, "--exposure", str(path)), "exposure", "target")

    def test_unreadable_input_exits_2(self):
        self.assert_error(self.run_cli(synth_path=self.tmp / "missing.json"), "unreadable")

    def test_non_utf8_input_exits_2(self):
        bad = self.tmp / "bad.bin"
        bad.write_bytes(b"\xff\xfe\x00")
        exposure = self.tmp / "exposure.json"
        exposure.write_text(json.dumps(self.synth))
        for label in ("synthesis", "scan", "exposure"):
            with self.subTest(label):
                sp, dp, extra = self.tmp / "s.json", self.tmp / "d.json", []
                sp.write_text(json.dumps(self.synth))
                dp.write_text(json.dumps(self.scan))
                if label == "synthesis":
                    sp = bad
                elif label == "scan":
                    dp = bad
                else:
                    extra = ["--exposure", str(bad)]
                proc = subprocess.run(
                    [sys.executable, str(SCRIPT), str(sp), str(dp), *extra], capture_output=True, text=True
                )
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertIn(f"unreadable {label} document", json.loads(proc.stderr)["error"])

    def test_malformed_synthesis_exits_2(self):
        self.assert_error(self.run_cli({"target": self.synth["target"]}), "synthesis")

    def test_health_entry_without_service_id_exits_2_with_a_named_error(self):
        synth = copy.deepcopy(self.synth)
        del synth["health"][0]["service_id"]
        proc = self.run_cli(synth)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stderr)["error"], "synthesis health[0]: missing 'service_id'")

    def test_non_list_health_says_so_instead_of_claiming_it_is_missing(self):
        synth = copy.deepcopy(self.synth)
        synth["health"] = {"service_id": "x"}
        proc = self.run_cli(synth)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stderr)["error"], "synthesis 'health' must be a list, not dict")

    def test_scan_record_without_file_or_line_exits_2_with_a_named_error(self):
        cases = {
            "no file": {"line": 3},
            "no line": {"file": "a.tf"},
            "string line": {"file": "a.tf", "line": "3"},
            "bool line": {"file": "a.tf", "line": True},
            "not an object": "a.tf:3",
        }
        for key in ("alarm_defs", "health_checks"):
            for label, record in cases.items():
                with self.subTest(key=key, case=label):
                    scan = copy.deepcopy(self.scan)
                    scan["findings"][key].append(record)
                    proc = self.run_cli(scan=scan)
                    self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                    self.assertIn(f"scan findings.{key}[", json.loads(proc.stderr)["error"])
                    self.assertNotIn("Traceback", proc.stderr)

    def test_exposure_health_entry_without_service_id_exits_2_with_a_named_error(self):
        exposure = copy.deepcopy(self.synth)
        del exposure["health"][0]["service_id"]
        path = self.tmp / "exposure.json"
        path.write_text(json.dumps(exposure))
        proc = self.run_cli(None, None, "--exposure", str(path))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stderr)["error"], "exposure health[0]: missing 'service_id'")


class TestUnrecognizedEnums(unittest.TestCase):
    """Issue 130, Finding 17: an unrecognized lifecycle or platform kind is rejected, not silently excluded."""

    APPLICABLE = ("cpu", "memory", "disk", "gpu", "cloud-service")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root, self.synth, self.scan = _world(self._tmp.name)

    def _platform(self, kind):
        dep = {
            "id": "platform:box",
            "name": "box",
            "lifecycle": "run",
            "evidence": [],
            "related_ids": [],
            "resilience": {"timeout": None, "retry": None, "fallback": None, "health_check": None, "on_path": []},
            "details": {"kind": kind, "declared_value": "2"},
        }
        self.synth["inventory"]["categories"]["platform"] = {"status": "discovered", "dependencies": [dep]}

    def test_unrecognized_lifecycle_is_rejected(self):
        _service(self.synth)["lifecycle"] = "runtime"
        with self.assertRaisesRegex(EvidenceError, "lifecycle 'runtime'"):
            build_worklist(self.synth, self.scan, MODES)

    def test_unrecognized_platform_kind_is_rejected(self):
        self._platform("bogus")
        with self.assertRaisesRegex(EvidenceError, "details.kind 'bogus'"):
            build_worklist(self.synth, self.scan, MODES)

    def test_bad_platform_kind_is_rejected_even_for_a_build_dependency(self):
        self._platform("bogus")
        self.synth["inventory"]["categories"]["platform"]["dependencies"][0]["lifecycle"] = "build"
        with self.assertRaisesRegex(EvidenceError, "details.kind 'bogus'"):
            build_worklist(self.synth, self.scan, MODES)

    def test_health_entry_without_service_id_is_a_named_error(self):
        del self.synth["health"][0]["service_id"]
        with self.assertRaisesRegex(EvidenceError, r"synthesis health\[0\]: missing 'service_id'"):
            build_worklist(self.synth, self.scan, MODES)

    def test_health_that_is_not_a_list_of_objects_is_a_named_error(self):
        self.synth["health"] = ["loose"]
        with self.assertRaisesRegex(EvidenceError, r"synthesis health\[0\]: not an object"):
            build_worklist(self.synth, self.scan, MODES)

    def test_uncorrelated_lists_are_sorted_by_file_and_line(self):
        template = dict(self.scan["findings"]["alarm_defs"][0])
        late = {**template, "file": "zz/late.tf", "line": 9, "name": "zz-unrelated", "resource": "zz-unrelated"}
        early = {**template, "file": "aa/early.tf", "line": 2, "name": "aa-unrelated", "resource": "aa-unrelated"}
        self.scan["findings"]["alarm_defs"] = [late, early, *self.scan["findings"]["alarm_defs"]]
        got = build_worklist(self.synth, self.scan, MODES)["uncorrelated"]["alarm_defs"]
        self.assertEqual(got, sorted(got, key=lambda r: (r["file"], r["line"])))
        self.assertLess(got.index(early), got.index(late))

    def test_each_declared_platform_kind_is_accepted_and_counted(self):
        for kind in PLATFORM_KINDS:
            with self.subTest(kind):
                self._platform(kind)
                excluded = build_worklist(self.synth, self.scan, MODES)["coverage"]["excluded"]
                self.assertEqual(excluded["not_applicable"], 0 if kind in self.APPLICABLE else 1)

    def test_platform_kinds_equal_the_platform_schema_enum(self):
        schema = json.loads((REPO / "discover/references/contracts/platform.schema.json").read_text())
        found = []

        def walk(node):
            if isinstance(node, dict):
                if node.get("enum") and "cpu" in node["enum"]:
                    found.append(node["enum"])
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)

        walk(schema)
        self.assertEqual([sorted(e) for e in found], [sorted(PLATFORM_KINDS)])

    def test_cli_exits_2_on_an_unrecognized_lifecycle(self):
        _service(self.synth)["lifecycle"] = "runtime"
        sp, dp = Path(self._tmp.name) / "s.json", Path(self._tmp.name) / "d.json"
        sp.write_text(json.dumps(self.synth))
        dp.write_text(json.dumps(self.scan))
        proc = subprocess.run([sys.executable, str(SCRIPT), str(sp), str(dp)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("lifecycle", json.loads(proc.stderr)["error"])


if __name__ == "__main__":
    unittest.main()

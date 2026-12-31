# tests/test_resilience_contract.py
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from discover_origins import DEPENDENCY_SCHEMAS, PROFILE_SCHEMAS
from resilience_fixtures import build_fixture, contract
from resiliencelib.modes import CATEGORIES, HANDLING_KINDS
from schema_check import validate

REPO = Path(__file__).resolve().parents[1]
CONTRACTS = REPO / "discover" / "references" / "contracts"
EXAMPLE = CONTRACTS / "examples" / "resilience.example.json"

SCHEMA = json.loads((CONTRACTS / "resilience.schema.json").read_text(encoding="utf-8"))
FINDING = SCHEMA["properties"]["findings"]["items"]["properties"]
REMEDIATION = FINDING["remediation"]["items"]["properties"]


def _example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def _errors(doc):
    return validate(doc, SCHEMA, base_dir=CONTRACTS)


class TestResilienceSchema(unittest.TestCase):
    def test_no_synthesis_digest_remains(self):
        inputs = SCHEMA["properties"]["inputs"]
        self.assertNotIn("synthesis_sha256", inputs["properties"])
        self.assertNotIn("synthesis_sha256", _example()["inputs"])
        doc = _example()
        doc["inputs"]["synthesis_sha256"] = "0" * 64
        self.assertTrue(_errors(doc))  # additionalProperties is false

    def test_schema_and_example_validate(self):
        self.assertEqual(_errors(_example()), [])

    def test_enums_are_pinned(self):
        self.assertEqual(FINDING["status"]["enum"], ["covered", "partial", "gap", "not_assessable"])
        self.assertEqual(FINDING["confidence"]["enum"], ["high", "low"])
        self.assertEqual(
            REMEDIATION["expected_signal"]["properties"]["kind"]["enum"], ["metric", "alarm", "log", "behavior"]
        )
        handling = FINDING["handling"]["items"]["properties"]
        self.assertEqual(handling["source"]["enum"], ["scan", "llm"])
        self.assertEqual(FINDING["requirement"]["properties"]["source"]["enum"], ["condition", "baseline"])
        self.assertEqual(handling["kind"]["enum"], list(HANDLING_KINDS))
        self.assertEqual(FINDING["category"]["enum"], list(CATEGORIES))

    def test_errors_are_optional_and_their_enums_closed(self):
        entry = SCHEMA["properties"]["errors"]["items"]["properties"]
        group = entry["groups"]["items"]["properties"]
        path = entry["paths"]["items"]["properties"]
        self.assertNotIn("errors", SCHEMA["required"])
        self.assertEqual(group["rest"]["enum"], ["caught", "not_determined"])
        self.assertEqual(
            group["reason"]["enum"],
            [None, "unclear-caller", "unclear-handling", "shared-package", "limit", "no-client-call"],
        )
        self.assertEqual(path["kind"]["enum"], ["top", "ignored", "stops", "handler"])
        self.assertEqual(path["through"]["items"]["enum"], ["callback", "interface"])
        self.assertEqual(path["result"]["enum"], ["uncaught", "ignored", "caught", "not_determined"])
        self.assertEqual(
            path["reason"]["enum"],
            [None, "unseen-handler", "not-an-entry-point", "not-an-error", "some-error-types"],
        )
        self.assertEqual(path["stops"]["enum"], [None, "request", "job", "process"])
        doc = _example()
        del doc["errors"]
        self.assertEqual(_errors(doc), [])

    def test_failure_mode_has_no_enum(self):
        mode = FINDING["failure_mode"]
        self.assertNotIn("enum", mode)
        self.assertIn("failure-modes.json", mode["description"])

    def test_malformed_documents_fail(self):
        def mutate(fn):
            doc = _example()
            fn(doc)
            return doc

        cases = {
            "unknown status": lambda d: d["findings"][0].update(status="fine"),
            "stray finding key": lambda d: d["findings"][0].update(extra=1),
            "remediation without expected_signal": lambda d: d["findings"][1]["remediation"][0].pop("expected_signal"),
            "handling without source": lambda d: d["findings"][0]["handling"][0].pop("source"),
            "missing coverage": lambda d: d.pop("coverage"),
            "category missing package": lambda d: d["coverage"]["categories"].pop("package"),
            "category status fine": lambda d: d["coverage"]["categories"]["config"].update(status="fine"),
            "stray where key": lambda d: d["findings"][1]["remediation"][0]["where"].update(extra=1),
            "stray condition key": lambda d: d["findings"][0]["requirement"]["conditions"][0].update(extra=1),
            "stray convention key": lambda d: d["findings"][1]["remediation"][0]["expected_signal"]["conventions"][
                0
            ].update(extra=1),
            "stray swept key": lambda d: d["coverage"]["sweep"]["swept"][0].update(extra=1),
        }
        for label, fn in cases.items():
            with self.subTest(label):
                self.assertNotEqual(_errors(mutate(fn)), [])

    def test_category_blocks_are_identical(self):
        blocks = SCHEMA["properties"]["coverage"]["properties"]["categories"]["properties"]
        self.assertEqual(len(blocks), 6)
        first = blocks["config"]
        for name, block in blocks.items():
            self.assertEqual(block, first, name)


class TestResilienceExample(unittest.TestCase):
    def test_example_shows_every_required_part(self):
        self._assert_shows_every_required_part(_example())

    def test_required_parts_check_fails_on_a_damaged_example(self):
        def no_remediation(d):
            next(f for f in d["findings"] if f["status"] == "gap")["remediation"] = []

        def no_proposed(d):
            for f in d["findings"]:
                f["proposed"] = False

        def no_reason(d):
            next(f for f in d["findings"] if f["proposed"])["proposed_reason"] = ""

        def llm_not_assumed(d):
            d["assumptions"] = []

        def wrong_excluded(d):
            d["coverage"]["excluded"]["package"] = 0

        for mutate in (no_remediation, no_proposed, no_reason, llm_not_assumed, wrong_excluded):
            with self.subTest(mutate.__name__):
                doc = _example()
                mutate(doc)
                with self.assertRaises(AssertionError):
                    self._assert_shows_every_required_part(doc)

    def _assert_shows_every_required_part(self, doc):
        findings = doc["findings"]
        self.assertEqual(doc["contract_version"], "1.0.0")
        statuses = {f["status"] for f in findings}
        self.assertTrue({"covered", "partial", "gap"} <= statuses)
        for f in findings:
            if f["status"] in ("partial", "gap"):
                self.assertTrue(f["remediation"], f["id"])
                for item in f["remediation"]:
                    self.assertTrue(item["expected_signal"]["kind"])
                    self.assertTrue(item["expected_signal"]["description"])
        proposed = [f for f in findings if f["proposed"]]
        self.assertEqual(len(proposed), 1)
        self.assertTrue(proposed[0]["proposed_reason"])
        llm = [f for f in findings if any(h["source"] == "llm" for h in f["handling"])]
        self.assertEqual(len(llm), 1)
        self.assertEqual(llm[0]["confidence"], "low")
        assumed = {i for a in doc["assumptions"] for i in a.get("finding_ids", [])}
        self.assertIn(llm[0]["id"], assumed)
        self.assertEqual(doc["coverage"]["excluded"]["package"], 4)

    def test_example_statuses_match_the_task_table(self):
        got = {f["id"]: (f["requirement"]["source"], f["status"]) for f in _example()["findings"]}
        self.assertEqual(
            got,
            {
                "service:postgres-primary/unavailable": ("condition", "covered"),
                "service:postgres-primary/error_response": ("condition", "partial"),
                "service:postgres-primary/high_latency": ("condition", "covered"),
                "service:postgres-primary/low_throughput": ("condition", "partial"),
                "network:postgres-5432/unreachable": ("condition", "gap"),
                "network:postgres-5432/unresolvable": ("condition", "gap"),
                "network:postgres-5432/high_latency": ("baseline", "partial"),
                "network:postgres-5432/low_throughput": ("baseline", "gap"),
                "service:postgres-primary/replica_lag": ("baseline", "gap"),
            },
        )

    def test_example_citations_resolve_in_the_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._assert_citations_resolve(contract("/unused"), build_fixture(tmp))

    def test_citation_check_fails_on_a_dangling_citation(self):
        def past_the_end(d):
            d["findings"][0]["handling"][0]["evidence"] = "docker-compose.yml:9999"

        def missing_file(d):
            d["findings"][0]["handling"][0]["evidence"] = "nope/missing.go:1"

        def new_file_that_exists(d):
            where = next(r["where"] for f in d["findings"] for r in f["remediation"] if r["where"]["new_file"])
            where["path"] = "docker-compose.yml"

        for mutate in (past_the_end, missing_file, new_file_that_exists):
            with self.subTest(mutate.__name__):
                doc = contract("/unused")
                mutate(doc)
                with tempfile.TemporaryDirectory() as tmp, self.assertRaises((AssertionError, OSError)):
                    self._assert_citations_resolve(doc, build_fixture(tmp))

    def _assert_citations_resolve(self, doc, root):
        citations = []
        for f in doc["findings"]:
            citations += [h["evidence"] for h in f["handling"]]
            for r in f["remediation"]:
                citations += [c["evidence"] for c in r["expected_signal"]["conventions"]]
                where = r["where"]
                if not where["new_file"] and where["line"] is not None:
                    citations.append(f"{where['path']}:{where['line']}")
        self.assertTrue(citations)
        for cite in citations:
            path, _, line = cite.rpartition(":")
            lines = (root / path).read_text(encoding="utf-8").splitlines()
            self.assertTrue(1 <= int(line) <= len(lines), cite)
        for f in doc["findings"]:
            for r in f["remediation"]:
                where = r["where"]
                self.assertEqual((root / where["path"]).exists(), not where["new_file"], where["path"])

    def test_fixture_lines_carry_the_documented_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._assert_fixture_lines(build_fixture(tmp))

    def test_fixture_line_check_fails_when_a_line_moves(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_fixture(tmp)
            pool = root / "internal" / "db" / "pool.go"
            pool.write_text("// shifted\n" + pool.read_text(encoding="utf-8"), encoding="utf-8")
            with self.assertRaises(AssertionError):
                self._assert_fixture_lines(root)

    def _assert_fixture_lines(self, root):
        def at(path, n):
            return (root / path).read_text(encoding="utf-8").splitlines()[n - 1]

        self.assertIn("postgres:", at("docker-compose.yml", 12))
        self.assertIn("healthcheck:", at("docker-compose.yml", 19))
        self.assertIn("redis:", at("docker-compose.yml", 23))
        self.assertIn("healthcheck:", at("docker-compose.yml", 27))
        self.assertIn("promauto.NewCounter(", at("internal/db/pool.go", 20))
        self.assertIn("context.WithTimeout(", at("internal/db/pool.go", 44))
        self.assertIn("slog.Error(", at("internal/db/pool.go", 47))
        self.assertIn("ConnectTimeout = 3 * time.Second", at("internal/db/pool.go", 50))
        self.assertIn("alert: PostgresDown", at("k8s/rules.yaml", 9))

    def test_no_layer1_schema_refers_to_this_one(self):
        for name in PROFILE_SCHEMAS + DEPENDENCY_SCHEMAS:
            text = (CONTRACTS / f"{name}.schema.json").read_text(encoding="utf-8")
            self.assertNotIn("resilience.schema.json", text, name)


class TestFixtureHelpers(unittest.TestCase):
    def test_service_helpers_add_the_documented_entries(self):
        from resilience_fixtures import synthesis, with_compose_only_service, with_rust_only_service

        base = synthesis("/r")
        before = copy.deepcopy(base)
        rust = with_rust_only_service(base)
        compose = with_compose_only_service(base)
        self.assertEqual(base, before)
        by_id = lambda d: {x["id"]: x for x in d["inventory"]["categories"]["service"]["dependencies"]}  # noqa: E731
        self.assertEqual(by_id(rust)["service:legacy-queue"]["evidence"], ["legacy/worker.rs:3"])
        self.assertEqual(by_id(compose)["service:redis-cache"]["evidence"], ["docker-compose.yml:24"])
        self.assertEqual(by_id(compose)["service:redis-cache"]["name"], "redis")
        self.assertEqual(base["target"], "/r")


if __name__ == "__main__":
    unittest.main()

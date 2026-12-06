# tests/test_chaos_contract.py
import json
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from schema_check import validate

REPO = Path(__file__).resolve().parents[1]
CONTRACTS = REPO / "test-integration" / "references" / "contracts"
EXAMPLE = CONTRACTS / "examples" / "chaos-plan.example.json"
SCHEMA = json.loads((CONTRACTS / "chaos-plan.schema.json").read_text(encoding="utf-8"))

SUPPORTED = {
    "type",
    "enum",
    "required",
    "properties",
    "additionalProperties",
    "items",
    "minItems",
    "maxItems",
    "description",
    "title",
    "$schema",
}
SCENARIO_REQUIRED = SCHEMA["properties"]["scenarios"]["items"]["required"]
SCENARIO = SCHEMA["properties"]["scenarios"]["items"]["properties"]
CRITICALITY = ["critical", "high", "medium", "low"]
CATEGORIES = ["config", "network", "platform", "security", "service"]
FINDING_STATUSES = ["covered", "partial", "gap", "not_assessable"]


def _walk(node):
    """Yield every schema node: properties values, items, dict additionalProperties."""
    yield node
    for sub in node.get("properties", {}).values():
        yield from _walk(sub)
    if isinstance(node.get("items"), dict):
        yield from _walk(node["items"])
    if isinstance(node.get("additionalProperties"), dict):
        yield from _walk(node["additionalProperties"])


def _example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class TestChaosPlanSchema(unittest.TestCase):
    def test_schema_uses_only_the_supported_subset(self):
        for node in _walk(SCHEMA):
            self.assertLessEqual(set(node), SUPPORTED)

    def test_every_object_is_closed_and_fully_required(self):
        count = 0
        for node in _walk(SCHEMA):
            if "properties" in node:
                count += 1
                self.assertIs(node["additionalProperties"], False)
                # the plan's run_id (#156) is the one optional property, declared at the top level only
                optional = {"run_id"} if node is SCHEMA else set()
                self.assertEqual(sorted(node["required"]), sorted(set(node["properties"]) - optional))
        self.assertGreater(count, 10)

    def test_result_object_is_closed_and_fully_required_too(self):
        result = SCENARIO["result"]
        self.assertEqual(result["type"], ["object", "null"])
        self.assertIs(result["additionalProperties"], False)
        self.assertEqual(sorted(result["required"]), sorted(result["properties"]))

    def test_a_scenario_carries_one_finding_object(self):
        self.assertNotIn("findings", SCENARIO)
        self.assertIn("finding", SCENARIO_REQUIRED)
        self.assertNotIn("findings", SCENARIO_REQUIRED)
        self.assertEqual(SCENARIO["finding"]["type"], "object")
        self.assertEqual(SCENARIO["finding"]["required"], ["id", "status", "confidence"])
        self.assertIs(SCENARIO["finding"]["additionalProperties"], False)
        self.assertEqual(SCENARIO["finding"]["properties"]["status"]["enum"], FINDING_STATUSES)
        self.assertEqual(SCENARIO["finding"]["properties"]["confidence"]["enum"], ["high", "low"])

    def test_journey_baseline_and_restore_state_are_required_scenario_keys(self):
        self.assertIn("journey_baseline", SCENARIO_REQUIRED)
        self.assertIn("restore_state", SCENARIO_REQUIRED)
        self.assertEqual(SCENARIO["journey_baseline"]["required"], ["skipped", "note"])
        self.assertIs(SCENARIO["journey_baseline"]["additionalProperties"], False)

    def test_restore_state_object_is_closed_and_fully_required(self):
        restore = SCENARIO["restore_state"]
        self.assertEqual(restore["type"], ["object", "null"])
        self.assertIs(restore["additionalProperties"], False)
        self.assertEqual(restore["required"], ["method", "return_to_baseline"])
        self.assertEqual(sorted(restore["required"]), sorted(restore["properties"]))
        self.assertIn("never a credential or secret value", restore["description"].lower())

    def test_enums_are_the_pinned_values(self):
        self.assertEqual(SCENARIO["status"]["enum"], FINDING_STATUSES)
        self.assertEqual(SCENARIO["finding"]["properties"]["status"]["enum"], FINDING_STATUSES)
        self.assertEqual(SCENARIO["finding"]["properties"]["confidence"]["enum"], ["high", "low"])
        self.assertEqual(SCENARIO["category"]["enum"], CATEGORIES)
        self.assertEqual(SCENARIO["pass_criterion"]["properties"]["basis"]["enum"], ["target", "current"])
        self.assertEqual(SCENARIO["exposure_basis"]["enum"], ["links", "not_analyzed", "no_exposure_input"])
        exposed = SCENARIO["exposed_journeys"]["items"]["properties"]
        self.assertEqual(exposed["link_status"]["enum"], ["reachable", "not_reached", "unresolved"])
        self.assertEqual(exposed["business_criticality"]["enum"], CRITICALITY)
        self.assertEqual(SCENARIO["result"]["properties"]["outcome"]["enum"], ["pass", "fail", "not_observed"])
        signal = SCENARIO["expected_signals"]["items"]["properties"]
        self.assertEqual(signal["source"]["enum"], ["handling", "remediation"])
        self.assertEqual(signal["kind"]["enum"], ["metric", "alarm", "log", "behavior"])
        target = SCENARIO["targets"]["items"]["properties"]
        self.assertEqual(target["role"]["enum"], ["primary", "related"])
        self.assertEqual(target["category"]["enum"], CATEGORIES)
        self.assertEqual(SCENARIO["priority"]["properties"]["criticality"]["enum"], [*CRITICALITY, None])
        top = SCHEMA["properties"]
        steps = top["run_protocol"]["items"]["properties"]["id"]["enum"]
        self.assertEqual(
            steps,
            [
                "identify_environment",
                "baseline",
                "one_fault_at_a_time",
                "observe_and_judge",
                "restore_and_verify",
                "confirm_irreversible",
            ],
        )
        categories = top["coverage"]["properties"]["categories"]["properties"]
        self.assertEqual(sorted(categories), CATEGORIES)
        for name in CATEGORIES:
            self.assertEqual(
                categories[name]["properties"]["status"]["enum"],
                ["discovered", "not-applicable", "failed", "not-run"],
            )
        self.assertEqual(top["inputs"]["properties"]["journey_source"]["enum"], ["confirmed", "candidate", None])
        self.assertEqual(top["journeys"]["items"]["properties"]["business_criticality"]["enum"], CRITICALITY)

    def test_run_protocol_is_exactly_six_steps(self):
        protocol = SCHEMA["properties"]["run_protocol"]
        self.assertEqual(protocol["minItems"], 6)
        self.assertEqual(protocol["maxItems"], 6)

    def test_example_validates(self):
        self.assertEqual(validate(_example(), SCHEMA), [])

    def test_descriptions_pin_enum_meanings(self):
        basis = SCENARIO["pass_criterion"]["properties"]["basis"]["description"]
        self.assertIn("run again after remediation", basis)
        link = SCENARIO["exposed_journeys"]["items"]["properties"]["link_status"]["description"]
        self.assertIn("possibly exposed", link)
        self.assertIn("possibly exposed", SCENARIO["exposure_basis"]["description"])
        self.assertIn(
            "without data loss", SCENARIO["injection_methods"]["items"]["properties"]["reversible"]["description"]
        )
        outcome = SCENARIO["result"]["properties"]["outcome"]["description"]
        for phrase in ("every expected signal observed", "at least one was not seen", "contradicted"):
            self.assertIn(phrase, outcome)
        self.assertIn("file:line", SCENARIO["targets"]["items"]["properties"]["unresolved"]["description"])

    def test_exposure_basis_not_analyzed_means_outside_the_analyzed_universe(self):
        desc = SCENARIO["exposure_basis"]["description"]
        self.assertIn("not in the analyzed universe", desc)
        self.assertNotIn("was analyzed for exposure", desc)
        self.assertIn("possibly exposed to every journey", desc)
        self.assertIn("no exposure contract", desc)

    def test_link_status_unresolved_is_possibly_exposed(self):
        desc = SCENARIO["exposed_journeys"]["items"]["properties"]["link_status"]["description"]
        self.assertIn("unresolved: the path could not be determined", desc)

    def test_priority_fields_are_documented(self):
        priority = SCENARIO["priority"]["properties"]
        self.assertIn("1-based", priority["rank"]["description"])
        self.assertIn("null when no exposure contract was supplied", priority["criticality"]["description"])

    def test_criticality_description_is_true_for_partial_and_not_analyzed_links(self):
        desc = SCENARIO["priority"]["properties"]["criticality"]["description"]
        self.assertIn("highest business_criticality among all the journeys", desc)
        self.assertIn("not_analyzed", desc)
        self.assertIn("null when the exposure contract has no journeys", desc)
        self.assertNotIn("among the scenario's exposed journeys", desc)  # false for not_analyzed

    def test_scenarios_description_states_the_sort_key_in_order(self):
        desc = SCHEMA["properties"]["scenarios"]["description"]
        parts = (
            "priority.criticality, critical first and null last",
            "status, in the order gap, partial, not_assessable, covered",
            "proven first",
            "link_status reachable",
            "id",
        )
        positions = [desc.index(part) for part in parts]
        self.assertEqual(positions, sorted(positions))
        self.assertLess(desc.index("(2) status"), desc.index("(3) proven"))  # status before proven

    def test_scenario_flags_are_documented(self):
        self.assertIn("not_assessable", SCENARIO["limited"]["description"])
        self.assertIn("no injection method", SCENARIO["no_injection_method"]["description"])
        self.assertIn("none is reversible", SCENARIO["all_methods_irreversible"]["description"])
        self.assertIn("confirm_irreversible", SCENARIO["all_methods_irreversible"]["description"])

    def test_observed_signal_index_is_zero_based(self):
        signal = SCENARIO["result"]["properties"]["observed_signals"]["items"]["properties"]["signal"]
        self.assertIn("zero-based index into expected_signals", signal["description"])

    def test_unknown_values_and_extra_keys_are_rejected(self):
        for mutate in (
            lambda d: d["scenarios"][0].__setitem__("status", "maybe"),
            lambda d: d["scenarios"][0].__setitem__("extra", 1),
            lambda d: next(sc for sc in d["scenarios"] if sc["exposed_journeys"])["exposed_journeys"][0].__setitem__(
                "link_status", "maybe"
            ),
            lambda d: d["run_protocol"].pop(),
            lambda d: d["scenarios"][0].__setitem__("targets", []),
            lambda d: d["scenarios"][0].__setitem__("result", {"outcome": "maybe", "observed_signals": []}),
            lambda d: d["coverage"]["categories"]["config"].__setitem__("status", "skipped"),
        ):
            doc = _example()
            mutate(doc)
            self.assertNotEqual(validate(doc, SCHEMA), [])


if __name__ == "__main__":
    unittest.main()

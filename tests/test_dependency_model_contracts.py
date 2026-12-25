# tests/test_dependency_model_contracts.py
import json
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from discover_origins import DEPENDENCY_SCHEMAS, schema_paths
from schema_check import resolve_refs, validate
from depgraphlib.graph import build_graph
from depgraphlib.health import derive_health
from depscanlib.source import DYNAMIC_LOAD_PATTERNS

REPO = Path(__file__).resolve().parents[1]
CONTRACTS = REPO / "discover" / "references" / "contracts"
EXAMPLES = CONTRACTS / "examples"
CATEGORIES = ["config", "network", "package", "platform", "security", "service"]

VALUE_SHAPED = ("value", "secret", "token", "password", "passwd", "credential", "content", "material", "key")

# Enum membership pinned so a later rename (e.g. "object-store" ->
# "objectstore") fails a test instead of silently passing every example,
# since each example exercises only one enum member.
CATEGORY_DETAIL_ENUMS = {
    "service": {"kind": ["database", "cache", "queue", "object-store", "search", "api"]},
    "package": {"resolution": ["declared", "locked", "installed"]},
    "config": {"mechanism": ["env", "file", "flag", "remote", "constant", "unknown"]},
    "security": {"kind": ["secret", "credential-ref", "permission", "role", "policy", "certificate-ref"]},
    "platform": {
        "kind": ["cpu", "memory", "disk", "gpu", "arch", "os", "runtime-version", "cloud-service"],
        "source": ["dockerfile", "compose", "kubernetes", "iac", "ci", "manifest", "docs"],
    },
    "network": {
        "kind": ["hostname", "ip", "port", "dns", "egress", "proxy", "ingress"],
        "direction": ["inbound", "outbound", "internal", "unknown"],
    },
}

RESILIENCE_OBJECT_FACTS = ("timeout", "retry", "fallback", "health_check")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def is_value_shaped(name):
    """Substring match, not exact: a field named 'secret_value' or 'api_key'
    is just as much of a leak vector as one named 'value' outright."""
    lowered = name.lower()
    return any(banned in lowered for banned in VALUE_SHAPED)


class TestContractFilesExist(unittest.TestCase):
    def test_every_expected_schema_is_present(self):
        for path in schema_paths(CONTRACTS, DEPENDENCY_SCHEMAS):
            with self.subTest(schema=path.name):
                self.assertTrue(path.is_file())

    def test_every_category_has_an_example(self):
        for category in CATEGORIES:
            with self.subTest(category=category):
                self.assertTrue((EXAMPLES / f"{category}.example.json").exists())


class TestEnvelope(unittest.TestCase):
    def test_envelope_requires_version_target_and_categories(self):
        schema = load(CONTRACTS / "discovery.schema.json")
        self.assertEqual(schema["type"], "object")
        for field in ("contract_version", "target", "categories"):
            self.assertIn(field, schema["required"])
            self.assertIn(field, schema["properties"])

    def test_envelope_references_all_six_category_schemas(self):
        schema = load(CONTRACTS / "discovery.schema.json")
        refs = schema["properties"]["categories"]["properties"]
        self.assertEqual(sorted(refs), CATEGORIES)
        for category in CATEGORIES:
            with self.subTest(category=category):
                self.assertEqual(refs[category]["$ref"], f"{category}.schema.json")

    def test_envelope_resolves_without_error(self):
        resolved = resolve_refs(load(CONTRACTS / "discovery.schema.json"), CONTRACTS)
        item = resolved["properties"]["categories"]["properties"]["service"]
        self.assertIn("dependencies", item["properties"])


class TestExamplesValidate(unittest.TestCase):
    def test_each_example_validates_against_the_envelope(self):
        schema = load(CONTRACTS / "discovery.schema.json")
        for category in CATEGORIES:
            with self.subTest(category=category):
                instance = load(EXAMPLES / f"{category}.example.json")
                self.assertEqual(validate(instance, schema, base_dir=CONTRACTS), [])

    def test_seeded_by_label_is_not_validated(self):
        """Decision 4: the seeding contract's label is free text, so a rename never breaks validation."""
        schema = resolve_refs(load(CONTRACTS / "discovery.schema.json"), CONTRACTS)
        # The second label is split so the retired-name sweeps stay empty.
        for label in ("discover:topology", "profile" + ":topology"):
            with self.subTest(label=label):
                instance = load(EXAMPLES / "service.example.json")
                instance["seeded_by"]["contract"] = label
                self.assertEqual(validate(instance, schema), [])

    def test_ref_is_optional_and_needs_both_name_and_commit(self):
        for name in ("discovery", "synthesis"):
            with self.subTest(contract=name):
                schema = load(CONTRACTS / f"{name}.schema.json")
                example = "package" if name == "discovery" else "synthesis"
                instance = load(EXAMPLES / f"{example}.example.json")
                instance["ref"] = {"name": "main", "commit": "a" * 40}
                self.assertEqual(validate(instance, schema, base_dir=CONTRACTS), [])
                instance["ref"] = {"name": "main"}
                self.assertNotEqual(validate(instance, schema, base_dir=CONTRACTS), [])

    def test_each_example_populates_exactly_its_own_category(self):
        """D6: one skill emits a full envelope with one category populated."""
        for category in CATEGORIES:
            with self.subTest(category=category):
                instance = load(EXAMPLES / f"{category}.example.json")
                self.assertEqual(list(instance["categories"]), [category])

    def test_each_example_has_at_least_one_dependency_with_evidence(self):
        for category in CATEGORIES:
            with self.subTest(category=category):
                instance = load(EXAMPLES / f"{category}.example.json")
                deps = instance["categories"][category]["dependencies"]
                self.assertTrue(deps, "example has no dependencies to prove shape")
                for dep in deps:
                    self.assertTrue(dep["evidence"])
                    self.assertTrue(dep["id"].startswith(f"{category}:"))

    def test_every_example_declares_contract_version_1_1_0(self):
        for category in CATEGORIES:
            with self.subTest(category=category):
                self.assertEqual(load(EXAMPLES / f"{category}.example.json")["contract_version"], "1.1.0")

    def test_each_example_carries_at_least_one_null_resilience_fact(self):
        """The brief requires this; nothing pinned it before now."""
        for category in CATEGORIES:
            with self.subTest(category=category):
                instance = load(EXAMPLES / f"{category}.example.json")
                deps = instance["categories"][category]["dependencies"]
                facts = [dep["resilience"][fact] for dep in deps for fact in RESILIENCE_OBJECT_FACTS]
                self.assertIn(None, facts, "example declares no 'no declaration found' fact")


class TestSharedCore(unittest.TestCase):
    def test_every_category_item_refs_the_shared_core(self):
        for category in CATEGORIES:
            with self.subTest(category=category):
                schema = load(CONTRACTS / f"{category}.schema.json")
                item = schema["properties"]["dependencies"]["items"]
                self.assertEqual(item["$ref"], "dependency-core.schema.json")

    def test_core_requires_all_five_resilience_facts(self):
        """A skill must state 'no declaration found' explicitly, not by omission."""
        core = load(CONTRACTS / "dependency-core.schema.json")
        resilience = core["properties"]["resilience"]
        self.assertEqual(sorted(resilience["required"]), ["fallback", "health_check", "on_path", "retry", "timeout"])

    def test_each_resilience_fact_accepts_null(self):
        core = load(CONTRACTS / "dependency-core.schema.json")
        props = core["properties"]["resilience"]["properties"]
        for fact in ("timeout", "retry", "fallback", "health_check"):
            with self.subTest(fact=fact):
                self.assertIn("null", props[fact]["type"])

    def test_core_documents_that_null_is_not_confirmed_absent(self):
        text = (CONTRACTS / "dependency-core.schema.json").read_text(encoding="utf-8").lower()
        self.assertIn("no declaration was found", text)
        self.assertIn("never", text)

    def test_every_category_status_enum_is_the_same_three_values(self):
        for category in CATEGORIES:
            with self.subTest(category=category):
                schema = load(CONTRACTS / f"{category}.schema.json")
                self.assertEqual(schema["properties"]["status"]["enum"], ["discovered", "not-applicable", "failed"])

    def test_every_category_requires_assumptions(self):
        for category in CATEGORIES:
            with self.subTest(category=category):
                schema = load(CONTRACTS / f"{category}.schema.json")
                self.assertIn("assumptions", schema["required"])

    def test_every_category_details_rejects_unknown_properties(self):
        """A typo'd field name in a category's details object should fail a
        real validator, not silently pass through as an unknown key."""
        for category in CATEGORIES:
            with self.subTest(category=category):
                schema = load(CONTRACTS / f"{category}.schema.json")
                details = schema["properties"]["dependencies"]["items"]["properties"]["details"]
                self.assertEqual(details.get("additionalProperties"), False)

    def test_envelope_categories_rejects_unknown_properties(self):
        """A typo'd category key (e.g. "servcie") must fail a real validator,
        not merge silently into layer 2's key-union graph."""
        schema = load(CONTRACTS / "discovery.schema.json")
        categories = schema["properties"]["categories"]
        self.assertEqual(categories.get("additionalProperties"), False)

    def test_every_resilience_object_fact_rejects_unknown_properties(self):
        """Same guarantee as details objects: a typo'd resilience field
        should fail validation, not pass through silently."""
        core = load(CONTRACTS / "dependency-core.schema.json")
        props = core["properties"]["resilience"]["properties"]
        for fact in RESILIENCE_OBJECT_FACTS:
            with self.subTest(fact=fact):
                self.assertEqual(props[fact].get("additionalProperties"), False)


class TestEnumMembership(unittest.TestCase):
    """Each enum has exactly one member exercised by its example, so a
    silent rename would pass every other test in this suite. Pin the full
    membership here instead."""

    def test_category_details_enums_are_pinned(self):
        for category, fields in CATEGORY_DETAIL_ENUMS.items():
            schema = load(CONTRACTS / f"{category}.schema.json")
            details_props = schema["properties"]["dependencies"]["items"]["properties"]["details"]["properties"]
            for field, expected in fields.items():
                with self.subTest(category=category, field=field):
                    self.assertEqual(details_props[field]["enum"], expected)

    def test_core_on_path_enum_is_pinned(self):
        core = load(CONTRACTS / "dependency-core.schema.json")
        on_path = core["properties"]["resilience"]["properties"]["on_path"]
        self.assertEqual(on_path["items"]["enum"], ["startup", "request", "background", "build"])


class TestSecurityNeverCarriesValues(unittest.TestCase):
    """A discovery skill that writes credentials into a contract is a leak.
    The schema must give it nowhere to put one."""

    def test_security_details_declares_no_value_shaped_property(self):
        schema = load(CONTRACTS / "security.schema.json")
        details = schema["properties"]["dependencies"]["items"]["properties"]["details"]
        for name in details["properties"]:
            with self.subTest(field=name):
                self.assertFalse(is_value_shaped(name))

    def test_security_example_carries_no_value_shaped_key_anywhere(self):
        text = (EXAMPLES / "security.example.json").read_text(encoding="utf-8")
        for dep in json.loads(text)["categories"]["security"]["dependencies"]:
            for field in dep["details"]:
                with self.subTest(field=field):
                    self.assertFalse(is_value_shaped(field))

    def test_widened_value_shaped_list_does_not_false_positive_on_real_fields(self):
        """Guards the widening itself: security's own legitimate field names
        must survive the substring check that api_key-style names must not."""
        for name in ("kind", "provider", "scope", "granted_to", "rotation_declared"):
            with self.subTest(field=name):
                self.assertFalse(is_value_shaped(name))
        for name in ("api_key", "key_material", "secret_value", "value"):
            with self.subTest(field=name):
                self.assertTrue(is_value_shaped(name))

    def test_security_details_rejects_unknown_properties(self):
        """additionalProperties: false is inert to this repo's validator but
        enforced by real downstream validators — the guarantee in the
        description is only real once nothing unlisted can be written."""
        schema = load(CONTRACTS / "security.schema.json")
        details = schema["properties"]["dependencies"]["items"]["properties"]["details"]
        self.assertEqual(details.get("additionalProperties"), False)


class TestContractStaysInItsLayer(unittest.TestCase):
    def test_no_criticality_or_remediation_vocabulary(self):
        """Layers 2-4 judge; layer 1 reports. Banned words keep that boundary
        visible in review."""
        banned = ("criticality", "severity", "blast_radius", "remediation", "recommendation", "risk_score", "priority")
        for path in schema_paths(CONTRACTS, DEPENDENCY_SCHEMAS):
            text = path.read_text(encoding="utf-8").lower()
            for word in banned:
                with self.subTest(schema=path.name, word=word):
                    self.assertNotIn(word, text)

    def test_no_probing_vocabulary(self):
        """D3: nothing is measured, so nothing names a measurement."""
        banned = ("measured", "observed_latency", "reachable", "resolved_ip", "ping", "probe_result")
        for path in schema_paths(CONTRACTS, DEPENDENCY_SCHEMAS):
            text = path.read_text(encoding="utf-8").lower()
            for word in banned:
                with self.subTest(schema=path.name, word=word):
                    self.assertNotIn(word, text)


class TestLifecycle(unittest.TestCase):
    """Two values only. The build environment is a strict superset of the
    runtime environment, so a runtime dependency is present at build BECAUSE
    it is a runtime dependency -- `both` would record the containment twice."""

    def test_core_requires_lifecycle_with_exactly_two_values(self):
        core = load(CONTRACTS / "dependency-core.schema.json")
        self.assertIn("lifecycle", core["required"])
        self.assertEqual(core["properties"]["lifecycle"]["enum"], ["build", "run"])

    def test_no_schema_admits_a_both_value(self):
        for path in schema_paths(CONTRACTS, DEPENDENCY_SCHEMAS):
            with self.subTest(schema=path.name):
                self.assertNotIn('"both"', path.read_text(encoding="utf-8"))

    def test_every_example_dependency_declares_lifecycle(self):
        for category in CATEGORIES:
            instance = load(EXAMPLES / f"{category}.example.json")
            for dep in instance["categories"][category]["dependencies"]:
                with self.subTest(category=category, dep=dep["id"]):
                    self.assertIn(dep["lifecycle"], ("build", "run"))

    def test_package_example_is_build_and_service_example_is_run(self):
        pkg = load(EXAMPLES / "package.example.json")
        self.assertEqual(pkg["categories"]["package"]["dependencies"][0]["lifecycle"], "build")
        svc = load(EXAMPLES / "service.example.json")
        self.assertEqual(svc["categories"]["service"]["dependencies"][0]["lifecycle"], "run")


def package_example():
    return load(EXAMPLES / "package.example.json")


def package_schema():
    return load(CONTRACTS / "package.schema.json")


class TestPackageLoadingSites(unittest.TestCase):
    def sites_schema(self):
        details = package_schema()["properties"]["dependencies"]["items"]["properties"]["details"]
        return details, details["properties"]["loading_sites"]

    def test_schema_is_pinned(self):
        details, sites = self.sites_schema()
        self.assertNotIn("loading_sites", details["required"])
        self.assertEqual(sites["type"], "array")
        item = sites["items"]
        self.assertIs(item["additionalProperties"], False)
        self.assertEqual(item["required"], ["kind", "evidence"])
        self.assertEqual(
            item["properties"]["kind"]["enum"], ["dynamic-import", "native-library", "reflective-class", "jdbc-driver"]
        )
        self.assertEqual(item["properties"]["evidence"]["minItems"], 1)

    def test_kinds_match_the_scanner(self):
        _, sites = self.sites_schema()
        scanner = {kind for patterns in DYNAMIC_LOAD_PATTERNS.values() for _, kind in patterns}
        self.assertEqual(set(sites["items"]["properties"]["kind"]["enum"]), scanner)

    def test_malformed_sites_fail_validation(self):
        schema = package_schema()
        good = package_example()["categories"]["package"]
        self.assertEqual(validate(good, schema, base_dir=CONTRACTS), [])
        bad_sites = [
            [{"kind": "telepathy", "evidence": ["a.py:1"]}],
            [{"kind": "dynamic-import"}],
            [{"kind": "dynamic-import", "evidence": []}],
            [{"kind": "dynamic-import", "evidence": ["a.py:1"], "extra": 1}],
        ]
        for sites in bad_sites:
            with self.subTest(sites=sites):
                broken = json.loads(json.dumps(good))
                broken["dependencies"][-1]["details"]["loading_sites"] = sites
                self.assertNotEqual(validate(broken, schema, base_dir=CONTRACTS), [])

    def test_example_shows_a_loading_site(self):
        example = package_example()
        deps = [d for d in example["categories"]["package"]["dependencies"] if d["details"].get("loading_sites")]
        self.assertTrue(deps)
        for dep in deps:
            for site in dep["details"]["loading_sites"]:
                for item in site["evidence"]:
                    self.assertRegex(item, r".+:\d+$")
            for item in dep["evidence"]:
                self.assertNotRegex(item, r":\d+$")
            self.assertTrue(any(r.startswith("component:") for r in dep["related_ids"]))
        self.assertIsInstance(example["scan"], dict)
        self.assertIn("scan_version", example["scan"])
        self.assertIn("confidence", example["scan"])

    def test_scan_is_no_longer_documented_as_null_for_package(self):
        text = (CONTRACTS / "discovery.schema.json").read_text(encoding="utf-8")
        self.assertNotIn("null for the package category", text)


class TestSynthesisContract(unittest.TestCase):
    def test_schema_and_example_exist_and_validate(self):
        schema = load(CONTRACTS / "synthesis.schema.json")
        instance = load(EXAMPLES / "synthesis.example.json")
        self.assertEqual(validate(instance, schema, base_dir=CONTRACTS), [])

    def test_system_summary_is_optional_and_needs_evidence(self):
        schema = load(CONTRACTS / "synthesis.schema.json")
        instance = load(EXAMPLES / "synthesis.example.json")
        summary = instance.pop("system_summary")
        self.assertEqual(validate(instance, schema, base_dir=CONTRACTS), [])
        for bad in ({"paragraphs": summary["paragraphs"]}, {**summary, "evidence": []}):
            instance["system_summary"] = bad
            self.assertTrue(validate(instance, schema, base_dir=CONTRACTS))

    def test_requires_the_four_parts(self):
        schema = load(CONTRACTS / "synthesis.schema.json")
        for field in ("contract_version", "target", "inventory", "graph", "health", "assumptions"):
            self.assertIn(field, schema["required"])

    def test_edge_kinds_are_exactly_two(self):
        schema = load(CONTRACTS / "synthesis.schema.json")
        edge = schema["properties"]["graph"]["properties"]["edges"]["items"]
        self.assertEqual(edge["properties"]["kind"]["enum"], ["depends_on", "relates_to"])

    def test_condition_kinds_are_the_three_documented(self):
        schema = load(CONTRACTS / "synthesis.schema.json")
        cond = schema["properties"]["health"]["items"]["properties"]["conditions"]["items"]
        self.assertEqual(cond["properties"]["kind"]["enum"], ["presence", "bound", "upstream_health"])

    def test_inventory_provenance_is_optional_and_pinned(self):
        schema = load(CONTRACTS / "synthesis.schema.json")
        inventory = schema["properties"]["inventory"]
        self.assertNotIn("provenance", inventory["required"])
        provenance = inventory["properties"]["provenance"]
        self.assertEqual(sorted(provenance["properties"]), CATEGORIES)
        self.assertIs(provenance["additionalProperties"], False)
        for category, entry in provenance["properties"].items():
            with self.subTest(category=category):
                self.assertIs(entry["additionalProperties"], False)
                self.assertEqual(entry["required"], ["confidence"])
                self.assertEqual(entry["properties"]["confidence"]["enum"], ["high", "partial", "low", None])

    def test_provenance_rejects_unknown_category_and_unknown_confidence(self):
        schema = load(CONTRACTS / "synthesis.schema.json")
        for mutate in (
            lambda p: p.update({"servcie": {"confidence": "high"}}),
            lambda p: p["service"].update({"confidence": "medium"}),
            lambda p: p.update({"service": {}}),
        ):
            instance = load(EXAMPLES / "synthesis.example.json")
            mutate(instance["inventory"]["provenance"])
            self.assertTrue(validate(instance, schema, base_dir=CONTRACTS))
        instance = load(EXAMPLES / "synthesis.example.json")
        del instance["inventory"]["provenance"]
        self.assertEqual(validate(instance, schema, base_dir=CONTRACTS), [])

    def test_example_health_is_what_health_py_derives(self):
        """#126: the worked example must not drift from the code that produces health[]."""
        instance = load(EXAMPLES / "synthesis.example.json")
        self.assertEqual(instance["health"], derive_health(instance)["health"])

    def test_example_demonstrates_a_non_high_confidence(self):
        inventory = load(EXAMPLES / "synthesis.example.json")["inventory"]
        provenance = inventory["provenance"]
        self.assertEqual(set(provenance), set(inventory["categories"]))
        self.assertTrue(any(entry["confidence"] != "high" for entry in provenance.values()))

    def test_expectation_accepts_null(self):
        """null means no declaration was found -- never 'no bound needed'."""
        schema = load(CONTRACTS / "synthesis.schema.json")
        cond = schema["properties"]["health"]["items"]["properties"]["conditions"]["items"]
        self.assertIn("null", cond["properties"]["expectation"]["type"])

    def test_example_carries_a_null_expectation_and_a_declared_one(self):
        instance = load(EXAMPLES / "synthesis.example.json")
        expectations = [c["expectation"] for h in instance["health"] for c in h["conditions"]]
        self.assertIn(None, expectations)
        self.assertTrue(any(e is not None for e in expectations))

    def test_graph_nodes_and_health_subjects_resolve_to_inventory(self):
        """A consumer that joins a graph node to its inventory dependency --
        to reach its resilience facts, say -- must not KeyError. Scoped to
        graph.nodes and health[].conditions[].subject_id only: related_ids
        is deliberately out of scope, since layer 1 already tolerates an
        unresolved related_ids entry elsewhere."""
        instance = load(EXAMPLES / "synthesis.example.json")
        inventory_ids = {
            dep["id"] for category in instance["inventory"]["categories"].values() for dep in category["dependencies"]
        } | {c["id"] for c in instance["components"]}
        for node in instance["graph"]["nodes"]:
            with self.subTest(node=node["id"]):
                self.assertIn(node["id"], inventory_ids)
        for entry in instance["health"]:
            for condition in entry["conditions"]:
                with self.subTest(subject=condition["subject_id"]):
                    self.assertIn(condition["subject_id"], inventory_ids)

    def test_example_graph_is_what_build_graph_actually_produces(self):
        """I1: the shipped graph must be regenerated by running build_graph
        over the example's own inventory, never hand-edited. A hand-edit is
        exactly what produced the drift this test guards against."""
        instance = load(EXAMPLES / "synthesis.example.json")
        self.assertEqual(instance["graph"], build_graph(instance["inventory"], instance["components"]))

    def test_components_are_optional_first_party_nodes_and_health_anchors(self):
        """#83: a first-party component is a graph node (category component)
        and a health anchor, never an inventory entry."""
        schema = load(CONTRACTS / "synthesis.schema.json")
        self.assertNotIn("components", schema["required"])
        node = schema["properties"]["graph"]["properties"]["nodes"]["items"]
        self.assertIn("component", node["properties"]["category"]["enum"])
        self.assertNotIn("component", schema["properties"]["inventory"]["properties"]["categories"]["properties"])
        instance = load(EXAMPLES / "synthesis.example.json")
        self.assertEqual(instance["contract_version"], "1.1.0")
        component_ids = {c["id"] for c in instance["components"]}
        self.assertTrue(component_ids)
        self.assertTrue(all(i.startswith("component:") for i in component_ids))
        self.assertTrue(any(h["service_id"] in component_ids for h in instance["health"]))


class TestNoStateVocabulary(unittest.TestCase):
    """D9: states that are not encoded cannot be encoded wrongly. Defining
    `degraded` later must cost nothing in this schema."""

    def test_no_schema_declares_a_health_state_enum(self):
        for path in schema_paths(CONTRACTS, DEPENDENCY_SCHEMAS):
            text = path.read_text(encoding="utf-8")
            for state in ('"healthy"', '"degraded"', '"unhealthy"'):
                with self.subTest(schema=path.name, state=state):
                    self.assertNotIn(state, text)


if __name__ == "__main__":
    unittest.main()

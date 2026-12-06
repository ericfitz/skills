# tests/test_depgraph_health.py
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "discover" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from depgraph_fixtures import build_run, graph_path, plant_graph, run_depgraph, run_health
from depgraphlib.graph import link_graph
from depgraphlib.health import InvalidLoadingSiteError, derive_health
from depgraphlib.merge import merge_envelopes

EXAMPLES = REPO / "discover" / "references" / "contracts" / "examples"


def dep(id_, lifecycle="run", related=None, evidence=None, resilience=None, **details):
    return {
        "id": id_,
        "name": id_.split(":", 1)[1],
        "lifecycle": lifecycle,
        "evidence": evidence or [f"{id_}.go:1"],
        "related_ids": related or [],
        "resilience": resilience or {},
        "details": details,
    }


def document(*deps, components=()):
    cats = {}
    for d in deps:
        cats.setdefault(d["id"].split(":", 1)[0], []).append(d)
    merged = merge_envelopes(
        [{"target": "t", "categories": {c: {"status": "discovered", "dependencies": v}}} for c, v in cats.items()]
    )
    graph, _ = link_graph(merged, [{"name": c} for c in components])
    return {"inventory": merged, "graph": graph}


def conditions(result, service_id):
    entry = next(h for h in result["health"] if h["service_id"] == service_id)
    return [(c["kind"], c["subject_id"]) for c in entry["conditions"]]


class TestDerivationRules(unittest.TestCase):
    def test_service_gets_null_timeout_bound_when_nothing_declared(self):
        r = derive_health(document(dep("service:pg")))
        [c] = r["health"][0]["conditions"]
        self.assertEqual((c["kind"], c["expectation"], c["required_for"]), ("bound", None, []))
        self.assertEqual(c["evidence"], ["service:pg.go:1"])

    def test_declared_timeout_and_retry_become_bounds_with_expectation(self):
        r = derive_health(
            document(
                dep(
                    "service:pg",
                    resilience={
                        "timeout": {"value": "5s", "evidence": ["db.go:4"]},
                        "retry": {"description": "3x", "evidence": ["db.go:9"]},
                    },
                )
            )
        )
        exps = [c["expectation"] for c in r["health"][0]["conditions"]]
        self.assertEqual(
            exps, [{"value": "retry: 3x", "evidence": ["db.go:9"]}, {"value": "timeout: 5s", "evidence": ["db.go:4"]}]
        )

    def test_linked_dependencies_contribute_by_kind(self):
        r = derive_health(
            document(
                dep("service:api", related=["service:pg", "network:api-443"]),
                dep("service:pg"),
                dep("config:pg-url", related=["service:api"], mechanism="env"),
                dep("security:api-key", related=["service:api"], kind="secret"),
                dep("platform:mem", related=["service:api"], kind="memory", declared_value="512Mi"),
                dep("network:api-443"),
            )
        )
        self.assertEqual(
            conditions(r, "service:api"),
            [
                ("presence", "config:pg-url"),
                ("presence", "network:api-443"),
                ("presence", "security:api-key"),
                ("bound", "platform:mem"),
                ("bound", "service:api"),
                ("upstream_health", "service:pg"),
            ],
        )
        mem = next(c for c in r["health"][0]["conditions"] if c["subject_id"] == "platform:mem")
        self.assertEqual(mem["expectation"], {"value": "512Mi", "evidence": ["platform:mem.go:1"]})

    def test_packages_build_deps_and_runtime_versions_never_contribute(self):
        r = derive_health(
            document(
                dep("service:api", related=["package:lib", "security:ci-token", "platform:go-version"]),
                dep("package:lib"),
                dep("security:ci-token", lifecycle="build", kind="secret"),
                dep("platform:go-version", kind="runtime-version"),
            )
        )
        self.assertEqual(conditions(r, "service:api"), [("bound", "service:api")])
        self.assertEqual(r["unattached"], [])

    def test_build_service_gets_no_entry(self):
        self.assertEqual(derive_health(document(dep("service:ci", lifecycle="build")))["health"], [])

    def test_unattached_lists_failable_deps_with_no_service_link(self):
        r = derive_health(
            document(
                dep("config:flags", mechanism="remote"),
                dep("config:log-level", mechanism="env"),
                dep("network:dns-53"),
                dep("platform:cpu", kind="cpu"),
                dep("platform:img", kind="runtime-version"),
                dep("package:lib"),
            )
        )
        self.assertEqual(r, {"health": [], "unattached": ["config:flags", "network:dns-53", "platform:cpu"]})

    def test_link_in_either_direction_yields_one_condition(self):
        r = derive_health(
            document(
                dep("service:redis", related=["network:redis-6379"]),
                dep("network:redis-6379", related=["service:redis"]),
            )
        )
        self.assertEqual(
            conditions(r, "service:redis"), [("presence", "network:redis-6379"), ("bound", "service:redis")]
        )


class TestComponentAnchors(unittest.TestCase):
    """#83: a first-party component is a health anchor keyed like a service."""

    def test_component_entry_gathers_its_links_and_has_no_own_bounds(self):
        r = derive_health(
            document(
                dep("network:api-8080", related=["component:api"], direction="inbound"),
                dep("service:pg", related=["component:api"]),
                dep("platform:api-mem", related=["component:api"], kind="memory"),
                components=["api"],
            )
        )
        self.assertEqual(
            conditions(r, "component:api"),
            [("presence", "network:api-8080"), ("bound", "platform:api-mem"), ("upstream_health", "service:pg")],
        )
        self.assertNotIn("network:api-8080", r["unattached"])

    def test_a_service_link_written_as_service_attaches_to_the_component(self):
        r = derive_health(document(dep("network:api-8080", related=["service:api"]), components=["api"]))
        self.assertEqual(conditions(r, "component:api"), [("presence", "network:api-8080")])
        self.assertEqual(r["unattached"], [])

    def test_a_component_nothing_links_to_gets_no_entry(self):
        r = derive_health(document(dep("network:dns-53"), components=["api", "worker"]))
        self.assertEqual(r, {"health": [], "unattached": ["network:dns-53"]})

    def test_a_component_never_contributes_a_condition_to_a_service(self):
        r = derive_health(document(dep("service:pg", related=["component:api"]), components=["api"]))
        self.assertEqual(conditions(r, "service:pg"), [("bound", "service:pg")])

    def test_network_paths_chained_through_network_paths_attach(self):
        """An ingress fronting a listener is still the path to the component
        behind it: alb -> listener -> component, nodeport -> listener."""
        r = derive_health(
            document(
                dep("network:api-8080", related=["component:api"]),
                dep("network:alb-443", related=["network:api-8080"]),
                dep("network:dns-cname", related=["network:alb-443"]),
                dep("network:nodeport-30080", related=["network:api-8080"]),
                components=["api"],
            )
        )
        self.assertEqual(
            conditions(r, "component:api"),
            [
                ("presence", "network:alb-443"),
                ("presence", "network:api-8080"),
                ("presence", "network:dns-cname"),
                ("presence", "network:nodeport-30080"),
            ],
        )
        self.assertEqual(r["unattached"], [])

    def test_the_chain_walk_does_not_pass_through_a_non_network_node(self):
        r = derive_health(
            document(
                dep("network:api-8080", related=["component:api", "config:port"]),
                dep("config:port", related=["network:other-9090"], mechanism="env"),
                dep("network:other-9090"),
                components=["api"],
            )
        )
        self.assertEqual(conditions(r, "component:api"), [("presence", "network:api-8080")])
        self.assertEqual(r["unattached"], ["network:other-9090"])


class TestDeterminism(unittest.TestCase):
    def test_shuffled_input_gives_identical_output(self):
        doc = document(
            dep("service:api", related=["service:pg", "network:a", "config:b"]),
            dep("service:pg", related=["network:pg", "security:pw"]),
            dep("network:a"),
            dep("network:pg"),
            dep("config:b", mechanism="env"),
            dep("security:pw", kind="secret"),
            dep("platform:cpu", kind="cpu"),
        )
        expected = json.dumps(derive_health(doc), sort_keys=True)
        rng = random.Random(7)
        for _ in range(5):
            shuffled = json.loads(json.dumps(doc))
            rng.shuffle(shuffled["graph"]["edges"])
            rng.shuffle(shuffled["graph"]["nodes"])
            for block in shuffled["inventory"]["categories"].values():
                rng.shuffle(block["dependencies"])
            self.assertEqual(json.dumps(derive_health(shuffled), sort_keys=True), expected)


def used(*component_ids):
    return [{"component_id": c, "evidence": ["main.go:1"]} for c in component_ids]


class TestRequiredFor(unittest.TestCase):
    def test_required_for_from_used_by(self):
        r = derive_health(
            document(dep("service:pg", used_by=used("component:worker", "component:api")), components=("api", "worker"))
        )
        entry = next(h for h in r["health"] if h["service_id"] == "service:pg")
        self.assertTrue(entry["conditions"])
        for c in entry["conditions"]:
            self.assertEqual(c["required_for"], ["component:api", "component:worker"])

    def test_component_conditions_required_for_itself(self):
        r = derive_health(document(dep("service:pg", used_by=used("component:api")), components=("api",)))
        entry = next(h for h in r["health"] if h["service_id"] == "component:api")
        self.assertTrue(entry["conditions"])
        for c in entry["conditions"]:
            self.assertEqual(c["required_for"], ["component:api"])

    def test_component_anchor_required_for_only_itself(self):
        r = derive_health(
            document(
                dep("service:pg", used_by=used("component:api")),
                dep("service:cache", used_by=used("component:api")),
                components=("api", "worker"),
            )
        )
        entry = next(h for h in r["health"] if h["service_id"] == "component:api")
        self.assertTrue(entry["conditions"])
        for c in entry["conditions"]:
            self.assertEqual(c["required_for"], ["component:api"])

    def test_component_gets_upstream_health_on_used_service(self):
        r = derive_health(document(dep("service:pg", used_by=used("component:api")), components=("api",)))
        self.assertEqual(conditions(r, "component:api"), [("upstream_health", "service:pg")])

    def test_no_used_by_leaves_required_for_empty(self):
        r = derive_health(document(dep("service:pg"), components=("api",)))
        conds = [c for entry in r["health"] for c in entry["conditions"]]
        self.assertTrue(conds)
        for c in conds:
            self.assertEqual(c["required_for"], [])


SITE = [{"kind": "dynamic-import", "evidence": ["app/plugins.py:14"]}]


class TestDynamicallyLoadedPackages(unittest.TestCase):
    def test_dynamic_package_yields_presence_and_bundled_yields_none(self):
        r = derive_health(
            document(
                dep("package:plugin", related=["component:api"], evidence=["pyproject.toml"], loading_sites=SITE),
                dep("package:lib", related=["component:api"], evidence=["pyproject.toml"]),
                components=["api"],
            )
        )
        self.assertEqual(conditions(r, "component:api"), [("presence", "package:plugin")])
        [c] = r["health"][0]["conditions"]
        self.assertEqual(c["evidence"], ["app/plugins.py:14"])
        self.assertIsNone(c["expectation"])
        self.assertEqual(c["required_for"], ["component:api"])
        self.assertEqual(r["unattached"], [])

    def test_dynamic_package_linked_to_a_service_attaches_there(self):
        r = derive_health(
            document(dep("service:pg"), dep("package:driver", related=["service:pg"], loading_sites=SITE))
        )
        self.assertIn(("presence", "package:driver"), conditions(r, "service:pg"))

    def test_build_package_with_a_site_yields_nothing(self):
        r = derive_health(
            document(
                dep("package:plugin", lifecycle="build", related=["component:api"], loading_sites=SITE),
                components=["api"],
            )
        )
        self.assertEqual(r, {"health": [], "unattached": []})

    def test_unlinked_dynamic_package_is_unattached(self):
        r = derive_health(document(dep("package:plugin", loading_sites=SITE)))
        self.assertEqual(r, {"health": [], "unattached": ["package:plugin"]})

    def test_empty_loading_sites_is_bundled(self):
        r = derive_health(document(dep("package:plugin", loading_sites=[])))
        self.assertEqual(r, {"health": [], "unattached": []})

    def test_site_evidence_is_sorted_and_deduplicated(self):
        sites = [
            {"kind": "dynamic-import", "evidence": ["b.py:2", "a.py:10", "a.py:9"]},
            {"kind": "native-library", "evidence": ["a.py:9", "a.py:10"]},
        ]
        r = derive_health(
            document(dep("package:plugin", related=["component:api"], loading_sites=sites), components=["api"])
        )
        self.assertEqual(r["health"][0]["conditions"][0]["evidence"], ["a.py:10", "a.py:9", "b.py:2"])

    def test_site_evidence_without_a_line_number_is_rejected(self):
        bad = [{"kind": "dynamic-import", "evidence": ["app/plugins.py"]}]
        with self.assertRaises(InvalidLoadingSiteError) as ctx:
            derive_health(
                document(dep("package:plugin", related=["component:api"], loading_sites=bad), components=["api"])
            )
        self.assertIn("package:plugin", str(ctx.exception))

    def test_empty_evidence_and_unknown_kind_are_rejected(self):
        for site in (
            {"kind": "dynamic-import", "evidence": []},
            {"kind": "telepathy", "evidence": ["a.py:1"]},
            {"evidence": ["a.py:1"]},
        ):
            with self.subTest(site=site):
                with self.assertRaises(InvalidLoadingSiteError) as ctx:
                    derive_health(
                        document(
                            dep("package:plugin", related=["component:api"], loading_sites=[site]), components=["api"]
                        )
                    )
                self.assertIn("package:plugin", str(ctx.exception))

    def test_loading_kinds_are_pinned_to_the_schema_and_the_scanner(self):
        from depgraphlib.health import LOADING_KINDS
        from depscanlib.source import DYNAMIC_LOAD_PATTERNS

        schema = json.loads((REPO / "discover/references/contracts/package.schema.json").read_text())
        details = schema["properties"]["dependencies"]["items"]["properties"]["details"]
        enum = details["properties"]["loading_sites"]["items"]["properties"]["kind"]["enum"]
        scanner = {kind for patterns in DYNAMIC_LOAD_PATTERNS.values() for _, kind in patterns}
        self.assertEqual(set(LOADING_KINDS), set(enum))
        self.assertEqual(set(LOADING_KINDS), scanner)

    def test_a_non_list_loading_sites_is_rejected_even_when_falsy(self):
        for value in ({}, "", 0, False, "x", {"kind": "dynamic-import"}):
            with self.subTest(value=value), self.assertRaises(InvalidLoadingSiteError):
                derive_health(
                    document(dep("package:plugin", related=["component:api"], loading_sites=value), components=["api"])
                )
        for value in (None, []):
            with self.subTest(value=value):
                r = derive_health(document(dep("package:plugin", loading_sites=value)))
                self.assertEqual(r, {"health": [], "unattached": []})

    def test_cli_rejects_a_site_without_a_line_number(self):
        bad = [{"kind": "dynamic-import", "evidence": ["app/plugins.py"]}]
        doc = document(dep("package:plugin", related=["component:api"], loading_sites=bad), components=["api"])
        run = build_run()
        plant_graph(run, json.dumps(doc))
        code, _, err = run_health(run)
        self.assertEqual(code, 2)
        self.assertIn("invalid loading site", json.loads(err)["error"])


class TestCli(unittest.TestCase):
    def test_output_validates_as_synthesis_health(self):
        synthesis = json.loads((EXAMPLES / "synthesis.example.json").read_text())
        run = build_run()
        plant_graph(run, json.dumps(synthesis))
        first = run_health(run)
        health_file = graph_path(run).parent / "health.json"
        first_bytes = health_file.read_bytes()
        second = run_health(run)
        self.assertEqual(first[0], 0, first[2])
        self.assertEqual(second[0], 0)
        self.assertEqual(first_bytes, health_file.read_bytes())
        synthesis["health"] = first[1]["health"]
        self.assertTrue(synthesis["health"])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.json"
            out.write_text(json.dumps(synthesis))
            check = subprocess.run(
                [sys.executable, str(SCRIPTS / "validate.py"), "synthesis", str(out)], capture_output=True, text=True
            )
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_non_depgraph_input_exits_2(self):
        run = build_run()
        plant_graph(run, "{}")
        self.assertEqual(run_health(run)[0], 2)

    def test_health_reads_the_scratch_graph(self):
        run = build_run([SERVICE_ENVELOPE])
        code, _, err = run_health(run)
        self.assertEqual(code, 2)
        self.assertIn("depgraph.py --run", json.loads(err)["error"])
        self.assertEqual(run_depgraph(run)[0], 0)
        code, result, err = run_health(run)
        self.assertEqual(code, 0, err)
        self.assertEqual(set(result), {"health", "unattached"})
        self.assertTrue((graph_path(run).parent / "health.json").is_file())

    def test_health_names_the_missing_step_when_the_graph_is_absent_or_unreadable(self):
        run = build_run()
        for text, needle in ((None, "depgraph.py --run"), ("{not json", "unreadable")):
            with self.subTest(text=text):
                if text is not None:
                    plant_graph(run, text)
                code, _, err = run_health(run)
                self.assertEqual(code, 2)
                self.assertIn(needle, json.loads(err)["error"])
                self.assertIn(run.run_id, json.loads(err)["error"])


SERVICE_ENVELOPE = {"categories": {"service": {"status": "discovered", "assumptions": [], "dependencies": []}}}


if __name__ == "__main__":
    unittest.main()

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test-integration" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from chaos_fixtures import (
    PROFILE,
    add_dependency,
    exposure_doc,
    exposure_with,
    finding,
    irreversible_table,
    resilience_doc,
    synthesis_doc,
)
from chaoslib.cli import ChaosError
from chaoslib.generate import JOURNEY_BASELINE_SKIPPED_NOTE, basis_for, build_plan, sort_key
from chaoslib.inputs import STATUSES, read_exposure, read_profile, read_resilience, read_synthesis
from chaoslib.methods import load_methods
from chaoslib.protocol import RUN_PROTOCOL
from chaoslib.schema import load_schema, validate

NO_EXPOSURE_REASON = "No exposure contract was supplied; scenarios are ordered by status alone."
SVC = "service:postgres-primary"
NET = "network:postgres-5432"
EXPECTED_ORDER = [  # all critical: status first (gap, partial, covered), then proven, then id
    f"{NET}/low_throughput",
    f"{NET}/unreachable",
    f"{NET}/unresolvable",
    f"{SVC}/error_response",
    f"{SVC}/low_throughput",
    f"{NET}/high_latency",
    f"{SVC}/high_latency",
    f"{SVC}/unavailable",
]


def res(findings=None, **states) -> dict:
    """A resilience document with the given findings (or the example's) and category states."""
    doc = resilience_doc()
    if findings is not None:
        doc["findings"] = findings
        doc["assumptions"] = []
    for category, state in states.items():
        doc["coverage"]["categories"][category] = {"status": state, "confidence": None}
    return doc


def plan(resilience=None, synthesis=None, exposure="example", profile=PROFILE, table=None, accept=()) -> dict:
    accept = [] if accept == () else accept
    if exposure == "example":
        exposure = exposure_doc()
    return build_plan(
        read_resilience(resilience if resilience is not None else resilience_doc()),
        read_synthesis(synthesis if synthesis is not None else synthesis_doc()),
        None if exposure is None else read_exposure(exposure),
        None if profile is None else read_profile(profile),
        table if table is not None else load_methods(),
        accept,
    )


def scenario(doc: dict, scenario_id: str) -> dict:
    return next(s for s in doc["scenarios"] if s["id"] == scenario_id)


def two_services(link_status="reachable", a_status="covered", b_status="gap", b_crit="low"):
    """Services a and b; a links to a critical journey, b to a journey of b_crit."""
    synthesis = synthesis_doc()
    for name in ("a", "b"):
        add_dependency(synthesis, "service", f"service:{name}", name, [f"{name}.yml:3"])
    findings = [
        finding(
            "service:a", "unavailable", a_status, handling=[("fallback", "a.go:5")] if a_status == "covered" else ()
        ),
        finding("service:b", "unavailable", b_status),
    ]
    exposure = exposure_with(
        [("J1", "Checkout", "critical"), ("J2", "Browse", b_crit)],
        [("J1", "service:a", link_status), ("J2", "service:b", "reachable")],
    )
    return plan(res(findings), synthesis, exposure)


def test_one_scenario_per_dependency_and_mode():
    doc = plan()
    assert [s["id"] for s in doc["scenarios"]] == EXPECTED_ORDER
    assert [s["priority"]["rank"] for s in doc["scenarios"]] == list(range(1, 9))
    assert doc["contract_version"] == "1.0.0"
    assert all(s["result"] is None for s in doc["scenarios"])


def test_proposed_mode_is_skipped_unless_accepted():
    doc = plan()
    assert doc["skipped_proposed"][0]["finding_id"] == f"{SVC}/replica_lag"
    assert doc["skipped_proposed"][0]["reason"]
    assert f"{SVC}/replica_lag" not in [s["id"] for s in doc["scenarios"]]
    accepted = plan(accept=["replica_lag"])
    sc = scenario(accepted, f"{SVC}/replica_lag")
    assert sc["proposed"] is True
    assert sc["injection_methods"] == []
    assert sc["no_injection_method"] is True
    assert sc["all_methods_irreversible"] is False
    assert accepted["skipped_proposed"] == []
    assert accepted["inputs"]["accepted_proposed"] == ["replica_lag"]


@pytest.mark.parametrize("names", [["unavailable"], ["no_such_mode"]])
def test_accept_proposed_rejects_vocabulary_and_unknown_names(names):
    with pytest.raises(ChaosError, match=names[0]):
        plan(accept=names)


def test_accept_proposed_is_sorted_and_deduplicated():
    doc = plan(accept=["replica_lag", "replica_lag"])
    assert doc["inputs"]["accepted_proposed"] == ["replica_lag"]


def test_unmapped_non_proposed_mode_is_rejected():
    with pytest.raises(ChaosError, match="brownout"):
        plan(res([finding(SVC, "brownout", "gap")]))


def test_proposed_finding_with_a_vocabulary_mode_is_rejected():
    with pytest.raises(ChaosError, match="unavailable"):
        plan(res([finding(SVC, "unavailable", "gap", proposed=True)]))


def test_duplicate_finding_ids_are_rejected():
    resilience = read_resilience(res([finding(SVC, "unavailable", "gap")]))
    resilience["findings"].append(copy.deepcopy(resilience["findings"][0]))
    with pytest.raises(ChaosError, match="duplicate finding id"):
        build_plan(resilience, read_synthesis(synthesis_doc()), None, None, load_methods())


@pytest.mark.parametrize(
    "dependency_id, category",
    [
        ("package:libpq-16", "service"),
        ("package:libpq-16", "package"),
        ("network:x", "service"),
        ("bogus:x", "service"),
    ],
)
def test_finding_whose_dependency_prefix_is_not_its_category_is_rejected(dependency_id, category):
    resilience = read_resilience(res([finding(SVC, "unavailable", "gap")]))
    resilience["findings"][0].update(dependency_id=dependency_id, category=category)
    resilience["findings"][0]["id"] = f"{dependency_id}/unavailable"
    with pytest.raises(ChaosError, match=dependency_id.split(":")[0]):
        build_plan(resilience, read_synthesis(synthesis_doc()), None, None, load_methods())


@pytest.mark.parametrize(
    "bad", [None, 3, ("replica_lag",), {"replica_lag"}, {"replica_lag": 1}, "replica_lag", b"x", [1], [None], [["x"]]]
)
def test_accept_proposed_must_be_a_list_of_strings(bad):
    with pytest.raises(ChaosError, match="accept_proposed"):
        plan(accept=bad)


def test_accept_proposed_one_shot_generator_is_rejected_not_dropped():
    with pytest.raises(ChaosError, match="accept_proposed"):
        plan(accept=(n for n in ["replica_lag"]))


def test_accepted_name_whose_only_finding_is_in_an_unavailable_category_is_recorded_without_a_scenario():
    findings = [finding(NET, "replica_lag", "gap", category="network", proposed=True)]
    doc = plan(res(findings, network="failed"), accept=["replica_lag"])
    assert doc["inputs"]["accepted_proposed"] == ["replica_lag"]
    assert doc["scenarios"] == [] and doc["skipped_proposed"] == []


def test_not_reached_and_unresolved_links_are_kept_as_exposed_journeys():
    synthesis = synthesis_doc()
    add_dependency(synthesis, "service", "service:a", "a", ["a.yml:3"])
    exposure = exposure_with(
        [("J1", "Checkout", "critical"), ("J2", "Browse", "low")],
        [("J1", "service:a", "not_reached"), ("J2", "service:a", "unresolved")],
    )
    doc = plan(res([finding("service:a", "unavailable", "gap")]), synthesis, exposure)
    sc = doc["scenarios"][0]
    assert sc["exposure_basis"] == "links"
    assert [(j["journey_id"], j["link_status"]) for j in sc["exposed_journeys"]] == [
        ("J1", "not_reached"),
        ("J2", "unresolved"),
    ]
    assert sc["priority"]["criticality"] == "critical"
    assert "only possible" in sc["priority"]["rationale"]
    assert "possibly exposed to every journey" not in sc["priority"]["rationale"]
    assert sc["verify_steps"][1] == "Run each exposed journey and confirm it succeeds."


def test_conventions_and_confidence_are_copied_into_the_scenario():
    conv = {"description": "Metrics use the app_ prefix", "evidence": "m.go:3"}
    signal = {"kind": "metric", "description": "m", "conventions": [conv]}
    found = finding(SVC, "unavailable", "gap", signals=[signal])
    found["confidence"] = "low"
    sc = scenario(plan(res([found])), f"{SVC}/unavailable")
    assert sc["expected_signals"][0]["conventions"] == [conv]
    assert sc["finding"] == {"id": f"{SVC}/unavailable", "status": "gap", "confidence": "low"} and "findings" not in sc


def test_resilience_assumption_scenario_ids_are_limited_to_generated_scenarios():
    doc = res()
    doc["assumptions"].append(
        {
            "claim": "Ghost claim",
            "why_unconfirmed": "none",
            "finding_ids": [f"{SVC}/replica_lag", "service:ghost/unavailable", f"{SVC}/unavailable"],
        }
    )
    carried = next(a for a in plan(doc)["assumptions"] if a["claim"] == "Ghost claim")
    assert carried["scenario_ids"] == [f"{SVC}/unavailable"]


def test_rollup_is_gone():
    import chaoslib.generate

    assert not hasattr(chaoslib.generate, "rollup")


def test_step_3_uses_the_propose_and_confirm_wording():
    text = {p["id"]: p["instruction"] for p in RUN_PROTOCOL}["one_fault_at_a_time"]
    assert (
        "propose a method (including how it will be restored) and get the user's explicit confirmation before injecting, or skip the scenario"
        in text
    )
    assert "ask the user how" not in text


def test_protocol_names_the_two_scenario_fields_where_they_are_used():
    text = {p["id"]: p["instruction"] for p in RUN_PROTOCOL}
    assert "journey_baseline.skipped is true" in text["baseline"] and "currently quiet" in text["baseline"]
    assert (
        "fill in the scenario's restore_state" in text["baseline"]
        and "never a credential or secret value" in text["baseline"]
    )
    assert "journey_baseline.skipped is true" in text["observe_and_judge"]
    assert "restore_state" in text["restore_and_verify"] and "stop and tell the user" in text["restore_and_verify"]


def test_a_scenario_without_exposed_journeys_skips_the_journey_baseline_with_a_note():
    doc = plan(exposure=None)
    assert all(
        s["journey_baseline"] == {"skipped": True, "note": JOURNEY_BASELINE_SKIPPED_NOTE} for s in doc["scenarios"]
    )


def test_a_scenario_with_exposed_journeys_keeps_the_journey_baseline():
    linked = [s for s in plan()["scenarios"] if s["exposed_journeys"]]
    unlinked = [s for s in plan()["scenarios"] if not s["exposed_journeys"]]
    assert linked and unlinked
    assert all(s["journey_baseline"] == {"skipped": False, "note": None} for s in linked)
    assert all(s["journey_baseline"]["skipped"] for s in unlinked)  # exposure_basis not_analyzed


def test_restore_method_is_said_to_be_an_injection_method_class():
    text = {s["id"]: s["instruction"] for s in plan()["run_protocol"]}
    assert "class of one of the scenario's injection_methods" in text["baseline"]
    desc = load_schema()["properties"]["scenarios"]["items"]["properties"]["restore_state"]["description"]
    assert "class of one of the scenario's injection_methods" in desc


def test_restore_state_is_null_when_generated():
    assert all(s["restore_state"] is None for s in plan()["scenarios"])


def test_basis_for_rejects_unknown_status():
    with pytest.raises(ChaosError, match="bogus"):
        basis_for("bogus")
    assert [basis_for(s) for s in STATUSES] == ["current", "current", "current", "target"]


def test_basis_meaning_is_pinned_through_generation():
    doc = plan()
    for sc in doc["scenarios"]:
        assert (sc["status"] == "covered") == (sc["pass_criterion"]["basis"] == "target")
        if sc["pass_criterion"]["basis"] == "current":
            has_remediation = any(sig["source"] == "remediation" for sig in sc["expected_signals"])
            if has_remediation:
                assert "run this scenario again after remediation" in sc["pass_criterion"]["description"]
    covered = scenario(doc, f"{SVC}/unavailable")
    assert covered["status"] == "covered"
    assert {sig["source"] for sig in covered["expected_signals"]} == {"handling"}
    assert covered["pass_criterion"]["description"].startswith("Pass when every expected signal is observed")


def test_covered_signals_come_from_handling():
    sc = scenario(plan(), f"{SVC}/unavailable")
    assert [(s["kind"], s["evidence"]) for s in sc["expected_signals"]] == [
        ("behavior", "docker-compose.yml:19"),
        ("alarm", "k8s/rules.yaml:9"),
        ("log", "internal/db/pool.go:47"),
    ]
    assert all(s["finding_id"] == f"{SVC}/unavailable" and s["conventions"] == [] for s in sc["expected_signals"])
    assert sc["expected_signals"][1]["check"] == "The alarm fires, and clears after restore."
    assert sc["expected_signals"][1]["description"]


def test_default_handling_description_and_checks_by_kind():
    findings = [
        finding(
            SVC,
            "unavailable",
            "gap",
            handling=[("retry", "a.go:1"), ("metric", "a.go:2")],
            signals=[("log", "boom"), ("behavior", "degrades"), ("metric", "m")],
        )
    ]
    sigs = scenario(plan(res(findings)), f"{SVC}/unavailable")["expected_signals"]
    assert sigs[0]["description"] == "The existing retry handling takes effect under unavailable."
    assert [s["kind"] for s in sigs] == ["behavior", "metric", "log", "behavior", "metric"]
    assert [s["check"] for s in sigs] == [
        "The system behaves as described.",
        "The metric changes as described.",
        "A log entry matching the description appears.",
        "The system behaves as described.",
        "The metric changes as described.",
    ]


def test_partial_has_handling_then_remediation_signals():
    sc = scenario(plan(), f"{SVC}/error_response")
    assert [s["source"] for s in sc["expected_signals"]] == ["handling", "remediation"]
    assert sc["expected_signals"][1]["evidence"] is None
    assert sc["expected_signals"][1]["description"]


def test_not_assessable_is_limited_with_current_basis():
    findings = [finding(SVC, "unavailable", "not_assessable")]
    sc = scenario(plan(res(findings)), f"{SVC}/unavailable")
    assert sc["limited"] is True
    assert sc["pass_criterion"]["basis"] == "current"
    assert sc["expected_signals"] == []
    assert "not assessable" in sc["pass_criterion"]["description"]
    assert all(not s["limited"] for s in plan()["scenarios"])


def test_targets_for_a_service():
    sc = scenario(plan(), f"{SVC}/unavailable")
    primary, *related = sc["targets"]
    assert primary["id"] == SVC and primary["role"] == "primary"
    assert primary["evidence"] == ["docker-compose.yml:12", "internal/db/pool.go:41"]
    assert primary["unresolved"] is False and primary["reason"] is None
    by_id = {t["id"]: t for t in related}
    assert list(by_id) == [NET, "config:database-url"]
    assert {"name": "value", "value": "postgres:5432"} in by_id[NET]["descriptor"]
    assert by_id[NET]["role"] == "related" and by_id[NET]["unresolved"] is False
    cfg = by_id["config:database-url"]
    assert cfg["unresolved"] is True and cfg["evidence"] is None and cfg["reason"]
    assert cfg["category"] == "config" and cfg["name"] is None
    assert "component:api" not in by_id and not any(t["id"].startswith("package:") for t in sc["targets"])


def test_unresolved_target_is_in_assumptions_and_the_scenario_is_kept():
    doc = plan()
    claims = [a for a in doc["assumptions"] if "config:database-url" in a["claim"]]
    assert len(claims) == 1
    assert claims[0]["scenario_ids"] == sorted(
        f"{SVC}/{m}" for m in ("unavailable", "error_response", "low_throughput", "high_latency")
    )
    assert claims[0]["why_unconfirmed"]


def test_dependency_missing_from_inventory_keeps_its_scenario():
    findings = [finding("security:db-password", "authentication_failed", "gap", category="security")]
    doc = plan(res(findings, security="discovered"))
    sc = scenario(doc, "security:db-password/authentication_failed")
    primary = sc["targets"][0]
    assert primary["unresolved"] is True and primary["name"] == "db-password" and primary["category"] == "security"
    assert primary["evidence"] is None and "not in the synthesis inventory" in primary["reason"]
    assert any("security:db-password" in a["claim"] for a in doc["assumptions"])


def test_bare_path_evidence_is_unresolved():
    synthesis = synthesis_doc()
    add_dependency(synthesis, "service", "service:cache", "cache", ["go.mod"])
    doc = plan(res([finding("service:cache", "unavailable", "gap")]), synthesis)
    primary = doc["scenarios"][0]["targets"][0]
    assert primary["unresolved"] is True and primary["evidence"] is None
    assert primary["name"] == "cache" and "no file:line" in primary["reason"]


def test_config_default_is_not_in_the_plan():
    synthesis = synthesis_doc()
    add_dependency(
        synthesis,
        "config",
        "config:database-url",
        "DATABASE_URL",
        ["app.env:1"],
        details={"mechanism": "env", "key": "DATABASE_URL", "default": "SENTINEL"},
    )
    resilience = res(None, config="discovered")
    doc = plan(resilience, synthesis)
    assert "SENTINEL" not in json.dumps(doc)
    assert scenario(doc, f"{SVC}/unavailable")["targets"][2]["unresolved"] is False


def test_methods_follow_the_table_reversible_first():
    sc = scenario(plan(), f"{NET}/low_throughput")
    assert [m["class"] for m in sc["injection_methods"]] == ["bandwidth_throttle", "rate_throttle"]
    assert sc["no_injection_method"] is False and sc["all_methods_irreversible"] is False


def test_all_irreversible_methods_are_flagged_and_kept():
    findings = [finding(SVC, "authentication_failed", "gap")]
    doc = plan(res(findings), table=irreversible_table())
    sc = scenario(doc, f"{SVC}/authentication_failed")
    assert sc["all_methods_irreversible"] is True and sc["no_injection_method"] is False
    assert [m["reversible"] for m in sc["injection_methods"]] == [False]


def test_reversible_flag_meaning():
    table = irreversible_table()
    table["modes"]["authentication_failed"] = ["revoke_and_reissue_credential", "stop_service"]
    doc = plan(res([finding(SVC, "authentication_failed", "gap")]), table=table)
    methods = scenario(doc, f"{SVC}/authentication_failed")["injection_methods"]
    flags = [m["reversible"] for m in methods]
    assert flags == [True, False]
    assert scenario(doc, f"{SVC}/authentication_failed")["all_methods_irreversible"] is False


def test_without_exposure_says_so_and_orders_by_status():
    doc = plan(exposure=None)
    assert doc["journey_ordering"] == {"available": False, "reason": NO_EXPOSURE_REASON}
    assert doc["journeys"] == []
    assert doc["inputs"]["exposure_contract_version"] is None and doc["inputs"]["journey_source"] is None
    for sc in doc["scenarios"]:
        assert sc["priority"]["criticality"] is None
        assert sc["exposure_basis"] == "no_exposure_input" and sc["exposed_journeys"] == []
        assert "journey ordering unavailable" in sc["priority"]["rationale"]
    order = [STATUSES.index(s["status"]) for s in doc["scenarios"]]
    assert order == sorted(order)
    assert [s["id"] for s in doc["scenarios"]][:3] == [
        f"{NET}/low_throughput",
        f"{NET}/unreachable",
        f"{NET}/unresolvable",
    ]


def test_a_dependency_linked_only_to_a_low_journey_is_not_ranked_low():
    # service:b has one link, to the low journey; J1 (critical) has no link for it, so it is possibly exposed
    doc = two_services(a_status="covered", b_status="gap", b_crit="low")
    b = scenario(doc, "service:b/unavailable")
    assert b["priority"]["criticality"] == "critical"
    assert "criticality critical, only possible" in b["priority"]["rationale"]
    assert "1 journey(s) with no exposure link" in b["priority"]["rationale"]
    assert [(j["journey_id"], j["link_status"]) for j in b["exposed_journeys"]] == [("J2", "reachable")]
    assert "proven" not in b["priority"]["rationale"].replace("only possible", "")
    assert [s["priority"]["criticality"] for s in doc["scenarios"]] == ["critical", "critical"]


def test_a_fully_linked_dependency_has_no_unlinked_note():
    sc = scenario(plan(), f"{SVC}/unavailable")  # linked to both journeys in the published exposure example
    assert sc["priority"]["criticality"] == "critical" and "no exposure link" not in sc["priority"]["rationale"]


def test_partial_links_are_accepted_and_never_proven_below_the_top():
    # the review's scenario: J1 critical, J2 low; the only link of service:a is a reachable one to J2
    synthesis = synthesis_doc()
    add_dependency(synthesis, "service", "service:a", "a", ["a.yml:3"])
    exposure = exposure_with(
        [("J1", "Checkout", "critical"), ("J2", "Browse", "low")], [("J2", "service:a", "reachable")]
    )
    doc = plan(res([finding("service:a", "unavailable", "gap")]), synthesis, exposure)
    sc = doc["scenarios"][0]
    assert sc["priority"]["criticality"] == "critical"
    assert "criticality low" not in sc["priority"]["rationale"]
    assert "only possible" in sc["priority"]["rationale"] and "proven by" not in sc["priority"]["rationale"]


@pytest.mark.parametrize("link_status", ["reachable", "not_reached", "unresolved"])
def test_unproven_links_never_rank_lower(link_status):
    doc = two_services(link_status=link_status)
    sc = scenario(doc, "service:a/unavailable")
    assert sc["priority"]["criticality"] == "critical"
    assert sc["exposure_basis"] == "links"
    assert [(j["journey_id"], j["link_status"]) for j in sc["exposed_journeys"]] == [("J1", link_status)]
    # service:b is a gap, so it leads whatever the link status of service:a
    assert [s["id"] for s in doc["scenarios"]] == ["service:b/unavailable", "service:a/unavailable"]


def test_a_gap_network_scenario_ranks_above_a_covered_service_scenario_of_equal_criticality():
    doc = plan()
    ids = [s["id"] for s in doc["scenarios"]]
    gap_net, covered_svc = scenario(doc, f"{NET}/unreachable"), scenario(doc, f"{SVC}/unavailable")
    assert gap_net["priority"]["criticality"] == covered_svc["priority"]["criticality"] == "critical"
    assert (gap_net["status"], covered_svc["status"]) == ("gap", "covered")
    assert gap_net["priority"]["rank"] < covered_svc["priority"]["rank"]
    assert ids.index(f"{NET}/unreachable") < ids.index(f"{SVC}/unavailable")
    # proven (service) only breaks ties inside one status: partial service before partial network
    assert ids.index(f"{SVC}/low_throughput") < ids.index(f"{NET}/high_latency")


def test_status_is_ranked_before_proof_in_the_sort_key():
    def sc(status, link, ident):
        return {
            "id": ident,
            "status": status,
            "priority": {"criticality": "critical"},
            "exposed_journeys": [{"journey_id": "J", "business_criticality": "critical", "link_status": link}],
        }

    rows = [sc("covered", "reachable", "proven-covered"), sc("gap", "not_reached", "possible-gap")]
    assert [r["id"] for r in sorted(rows, key=sort_key)] == ["possible-gap", "proven-covered"]
    rows = [sc("gap", "not_reached", "a-possible"), sc("gap", "reachable", "b-proven")]
    assert [r["id"] for r in sorted(rows, key=sort_key)] == ["b-proven", "a-possible"]


def test_proven_reachable_ranks_before_only_possible_at_the_same_criticality_and_status():
    synthesis = synthesis_doc()
    for name in ("a", "b"):
        add_dependency(synthesis, "service", f"service:{name}", name, [f"{name}.yml:3"])
    findings = [finding("service:a", "unavailable", "gap"), finding("service:b", "unavailable", "gap")]
    exposure = exposure_with(
        [("J1", "Checkout", "critical")],
        [("J1", "service:a", "not_reached"), ("J1", "service:b", "reachable")],
    )
    doc = plan(res(findings), synthesis, exposure)
    assert [s["id"] for s in doc["scenarios"]] == ["service:b/unavailable", "service:a/unavailable"]
    assert "proven" in doc["scenarios"][0]["priority"]["rationale"]
    assert "only possible" in doc["scenarios"][1]["priority"]["rationale"]
    # equal proof: id decides
    exposure = exposure_with(
        [("J1", "Checkout", "critical")],
        [("J1", "service:a", "reachable"), ("J1", "service:b", "reachable")],
    )
    doc = plan(res(findings), synthesis, exposure)
    assert [s["id"] for s in doc["scenarios"]] == ["service:a/unavailable", "service:b/unavailable"]


def test_proof_is_judged_at_the_top_criticality_only():
    # a: reachable only to a low journey, unresolved to a critical one -> top critical is only possible
    synthesis = synthesis_doc()
    for name in ("a", "b"):
        add_dependency(synthesis, "service", f"service:{name}", name, [f"{name}.yml:3"])
    findings = [finding("service:a", "unavailable", "gap"), finding("service:b", "unavailable", "gap")]
    exposure = exposure_with(
        [("J1", "Checkout", "critical"), ("J2", "Browse", "low")],
        [
            ("J1", "service:a", "unresolved"),
            ("J2", "service:a", "reachable"),
            ("J1", "service:b", "reachable"),
        ],
    )
    doc = plan(res(findings), synthesis, exposure)
    assert [s["id"] for s in doc["scenarios"]] == ["service:b/unavailable", "service:a/unavailable"]


def test_sort_key_orders_null_criticality_last_then_status_proof_id():
    def sc(crit, link, status, ident):
        journeys = [] if link is None else [{"journey_id": "J", "business_criticality": crit, "link_status": link}]
        return {"id": ident, "status": status, "priority": {"criticality": crit}, "exposed_journeys": journeys}

    rows = [
        sc(None, None, "gap", "z"),
        sc("low", "reachable", "gap", "a"),
        sc("critical", "not_reached", "covered", "b"),
        sc("critical", "reachable", "covered", "c"),
        sc("critical", "reachable", "gap", "d"),
        sc("critical", "reachable", "gap", "a2"),
    ]
    # critical: gap before covered (d, a2 are proven gaps), then proven before possible; low; null last
    assert [r["id"] for r in sorted(rows, key=sort_key)] == ["a2", "d", "c", "b", "a", "z"]


def test_exposure_with_no_journeys_has_null_criticality():
    exposure = exposure_with([], [])
    doc = plan(exposure=exposure)
    assert doc["journey_ordering"] == {"available": True, "reason": None}
    assert all(s["priority"]["criticality"] is None and s["exposed_journeys"] == [] for s in doc["scenarios"])
    assert all(s["exposure_basis"] == "not_analyzed" for s in doc["scenarios"])


def test_dependency_without_links_is_possibly_exposed_to_every_journey():
    sc = scenario(plan(), f"{NET}/unreachable")
    assert sc["exposure_basis"] == "not_analyzed"
    assert sc["exposed_journeys"] == []
    assert sc["priority"]["criticality"] == "critical"
    assert "possibly exposed to every journey" in sc["priority"]["rationale"]
    assert "only possible" in sc["priority"]["rationale"]


def test_exposed_journeys_carry_link_status():
    doc = plan()
    for mode in ("unavailable", "error_response"):
        sc = scenario(doc, f"{SVC}/{mode}")
        assert sc["exposure_basis"] == "links"
        assert [(j["journey_id"], j["business_criticality"], j["link_status"]) for j in sc["exposed_journeys"]] == [
            ("J1", "critical", "reachable"),
            ("J2", "high", "unresolved"),
        ]
        assert "proven" in sc["priority"]["rationale"] and "only possible" not in sc["priority"]["rationale"]
    assert [j["id"] for j in doc["journeys"]] == ["J1", "J2"]
    assert doc["inputs"]["journey_source"] == "confirmed"


def test_run_protocol_is_embedded_and_states_the_safety_steps():
    doc = plan()
    assert doc["run_protocol"] == RUN_PROTOCOL
    assert [p["step"] for p in RUN_PROTOCOL] == [1, 2, 3, 4, 5, 6]
    assert [p["id"] for p in RUN_PROTOCOL] == [
        "identify_environment",
        "baseline",
        "one_fault_at_a_time",
        "observe_and_judge",
        "restore_and_verify",
        "confirm_irreversible",
    ]
    text = {p["id"]: p["instruction"] for p in RUN_PROTOCOL}
    assert "states explicitly that this is a test environment" in text["identify_environment"]
    assert "never fill one from the repository" in text["identify_environment"]
    assert "currently quiet" in text["baseline"]
    assert "one scenario only" in text["one_fault_at_a_time"]
    assert "If recovery cannot be verified, stop and tell the user" in text["restore_and_verify"]
    assert "explicit confirmation" in text["confirm_irreversible"]


def test_profile_supplied_and_absent():
    assert plan()["environment_profile"] == {"supplied": True, **PROFILE}
    assert plan(profile=None)["environment_profile"] == {
        "supplied": False,
        "name": None,
        "cloud": None,
        "addressing": [],
        "do_not_touch": [],
    }


def test_verify_steps_name_journeys_or_the_request_path():
    with_journeys = scenario(plan(), f"{SVC}/unavailable")["verify_steps"]
    assert with_journeys == [
        "Confirm every expected signal has returned to its baseline state.",
        "Run each exposed journey and confirm it succeeds.",
        "If recovery cannot be verified, stop and tell the user.",
    ]
    without = scenario(plan(), f"{NET}/unreachable")["verify_steps"]
    assert without[1] == "Exercise the dependent component's normal request path and confirm it succeeds."


def test_failed_and_not_run_categories_are_carried():
    doc = plan()
    cats = doc["coverage"]["categories"]
    assert cats["config"] == {"status": "not-run"}
    assert cats["service"] == {"status": "discovered"}
    claims = {a["claim"] for a in doc["assumptions"]}
    for category in ("config", "platform", "security"):
        assert any(f"'{category}'" in c and "not-run" in c for c in claims)
    assert not any("'service'" in c for c in claims)
    assert all(a["scenario_ids"] == [] for a in doc["assumptions"] if "not-run" in a["claim"])


@pytest.mark.parametrize("state", ["failed", "not-run"])
def test_no_scenario_exists_for_a_failed_or_not_run_category(state):
    findings = [
        finding(SVC, "unavailable", "gap"),
        finding(NET, "unreachable", "gap", category="network"),
        finding(NET, "replica_lag", "gap", category="network", proposed=True),
    ]
    doc = plan(res(findings, network=state))
    assert [s["id"] for s in doc["scenarios"]] == [f"{SVC}/unavailable"]
    assert doc["skipped_proposed"] == []
    assert doc["coverage"]["categories"]["network"]["status"] == state
    limit = [a for a in doc["assumptions"] if "'network'" in a["claim"]]
    assert len(limit) == 1 and state in limit[0]["claim"]
    assert "not a statement that nothing" in limit[0]["claim"]
    # the finding in the failed category does not even trigger vocabulary-drift errors
    doc = plan(res([finding(NET, "brownout", "gap", category="network")], network=state))
    assert doc["scenarios"] == []


def test_no_findings_still_yields_a_plan():
    doc = plan(res([]))
    assert doc["scenarios"] == [] and doc["skipped_proposed"] == []
    assert doc["coverage"]["categories"]["service"] == {"status": "discovered"}
    assert validate(doc, load_schema()) == []


def test_resilience_assumptions_are_carried_onto_scenarios():
    doc = plan()
    carried = next(a for a in doc["assumptions"] if "ConnectTimeout" in a["claim"])
    assert carried["scenario_ids"] == [f"{NET}/high_latency"]
    other = next(a for a in doc["assumptions"] if a["claim"].startswith("Nothing handles"))
    assert other["scenario_ids"] == sorted([f"{NET}/low_throughput", f"{NET}/unreachable", f"{NET}/unresolvable"])


def test_generation_is_deterministic_and_does_not_mutate_inputs():
    resilience = read_resilience(resilience_doc())
    synthesis = read_synthesis(synthesis_doc())
    exposure = read_exposure(exposure_doc())
    before = copy.deepcopy((resilience, synthesis, exposure))
    args = (resilience, synthesis, exposure, read_profile(PROFILE), load_methods())
    first = json.dumps(build_plan(*args), sort_keys=True)
    second = json.dumps(build_plan(*args), sort_keys=True)
    assert first == second
    assert (resilience, synthesis, exposure) == before
    reversed_findings = copy.deepcopy(resilience)
    reversed_findings["findings"].reverse()
    assert json.dumps(build_plan(reversed_findings, *args[1:]), sort_keys=True) == first


def test_generated_plan_matches_the_schema():
    assert validate(plan(), load_schema()) == []
    assert validate(plan(exposure=None, profile=None, accept=["replica_lag"]), load_schema()) == []
    assert validate(two_services(), load_schema()) == []


@pytest.mark.parametrize("state", ["not-applicable"])
def test_a_finding_in_a_not_applicable_category_is_a_named_input_error(state):
    doc = res(service=state)
    with pytest.raises(ChaosError) as caught:
        plan(doc)
    message = str(caught.value)
    assert message.startswith("resilience: finding 'service:postgres-primary/")
    assert "'service'" in message and repr(state) in message
    assert "internal error" not in message


@pytest.mark.parametrize("state", ["failed", "not-run"])
def test_a_finding_in_a_failed_or_not_run_category_still_yields_no_scenario(state):
    built = plan(res(service=state))
    assert all(not s["id"].startswith("service:") for s in built["scenarios"])


LONG_ID = "service:postgres-primary-with-a-long-name/authentication_failed"


def test_generator_errors_name_ids_over_sixty_characters_in_full():
    assert len(LONG_ID) > 60
    resilience = read_resilience(res([finding(SVC, "unavailable", "gap")]))
    resilience["findings"][0].update(dependency_id="network:x", category="service", id=LONG_ID)
    with pytest.raises(ChaosError) as caught:
        build_plan(resilience, read_synthesis(synthesis_doc()), None, None, load_methods())
    assert repr(LONG_ID) in str(caught.value) and "..." not in str(caught.value)
    resilience = read_resilience(res([finding(SVC, "unavailable", "gap")]))
    resilience["findings"][0]["id"] = LONG_ID
    resilience["findings"].append(copy.deepcopy(resilience["findings"][0]))
    with pytest.raises(ChaosError) as caught:
        build_plan(resilience, read_synthesis(synthesis_doc()), None, None, load_methods())
    assert repr(LONG_ID) in str(caught.value)
    doc = res([finding(SVC, "unavailable", "gap")], service="not-applicable")
    doc["findings"][0]["id"] = LONG_ID
    with pytest.raises(ChaosError) as caught:
        plan(doc)
    assert repr(LONG_ID) in str(caught.value) and "internal error" not in str(caught.value)


def test_generator_errors_bound_a_hostile_id():
    resilience = read_resilience(res([finding(SVC, "unavailable", "gap")]))
    resilience["findings"][0].update(dependency_id="network:x", category="service", id="q" * 100000)
    with pytest.raises(ChaosError) as caught:
        build_plan(resilience, read_synthesis(synthesis_doc()), None, None, load_methods())
    assert len(str(caught.value)) < 1500

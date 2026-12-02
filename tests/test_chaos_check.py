import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test-integration" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from chaos_fixtures import (
    PROFILE,
    exposure_doc,
    exposure_with,
    finding,
    irreversible_table,
    resilience_doc,
    synthesis_doc,
)
from chaoslib.check import check_plan
from chaoslib.generate import JOURNEY_BASELINE_SKIPPED_NOTE, build_plan
from chaoslib.inputs import STATUSES, read_exposure, read_profile, read_resilience, read_synthesis
from chaoslib.methods import load_methods
from chaoslib.protocol import RUN_PROTOCOL

SVC = "service:postgres-primary"
NET = "network:postgres-5432"
EXAMPLE = Path(__file__).resolve().parents[1] / "test-integration/references/contracts/examples/chaos-plan.example.json"


def make(resilience=None, exposure="example", profile=PROFILE, table=None, accept=(), synthesis=None) -> dict:
    exp = exposure_doc() if exposure == "example" else exposure
    return build_plan(
        read_resilience(resilience if resilience is not None else resilience_doc()),
        read_synthesis(synthesis if synthesis is not None else synthesis_doc()),
        None if exp is None else read_exposure(exp),
        None if profile is None else read_profile(profile),
        table if table is not None else load_methods(),
        list(accept),
    )


def base() -> dict:
    """A plan with every feature the rules touch: exposure, an accepted proposed mode, a skipped one."""
    resilience = resilience_doc()
    resilience["findings"].append(
        finding(NET, "clock_skew", "gap", category="network", proposed=True, signals=[("metric", "skew is visible")])
    )
    return make(resilience, accept=["replica_lag"])


def sc(plan: dict, scenario_id: str) -> dict:
    return next(s for s in plan["scenarios"] if s["id"] == scenario_id)


def variants():
    no_findings = resilience_doc()
    no_findings["findings"] = []
    no_findings["assumptions"] = []
    auth = resilience_doc()
    auth["findings"] = [
        finding(SVC, "unavailable", "gap", signals=[("alarm", "an alarm fires")]),
        finding(SVC, "authentication_failed", "gap", signals=[("log", "a log line")]),
    ]
    auth["assumptions"] = []
    return {
        "with_exposure": lambda: make(),
        "no_exposure": lambda: make(exposure=None),
        "replica_lag_accepted": lambda: base(),
        "irreversible_table": lambda: make(auth, table=irreversible_table()),
        "no_profile": lambda: make(profile=None),
        "no_findings": lambda: make(no_findings),
        "no_findings_no_exposure": lambda: make(no_findings, exposure=None),
    }


@pytest.mark.parametrize("name", list(variants()))
def test_generated_plans_pass(name):
    plan = variants()[name]()
    assert check_plan(plan, irreversible_table() if name == "irreversible_table" else load_methods()) == []


def test_example_passes_the_checker():
    assert check_plan(json.loads(EXAMPLE.read_text(encoding="utf-8")), load_methods()) == []


def test_base_plan_has_what_the_mutations_need():
    plan = base()
    assert check_plan(plan, load_methods()) == []
    replica = sc(plan, f"{SVC}/replica_lag")
    assert replica["proposed"] and replica["no_injection_method"]
    assert [s["failure_mode"] for s in plan["skipped_proposed"]] == ["clock_skew"]
    assert any(t["unresolved"] for t in sc(plan, f"{SVC}/unavailable")["targets"])
    assert sc(plan, f"{SVC}/unavailable")["status"] == "covered"
    assert [e["link_status"] for e in sc(plan, f"{SVC}/unavailable")["exposed_journeys"]] == ["reachable", "unresolved"]
    assert plan["skipped_proposed"]


def _set(path, value):
    def apply(plan):
        target = plan
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    return apply


def _covered(plan):
    return sc(plan, f"{SVC}/unavailable")


def _gap(plan):
    return sc(plan, f"{NET}/unreachable")


def _swap_first_two(plan):
    plan["scenarios"][0], plan["scenarios"][1] = plan["scenarios"][1], plan["scenarios"][0]
    plan["scenarios"][0]["priority"]["rank"], plan["scenarios"][1]["priority"]["rank"] = 1, 2


def _swap_proven_order(plan):
    # the superseded key (proven before status): a proven covered scenario ahead of a possibly-exposed gap
    scenarios = plan["scenarios"]

    def proven(s):
        return 0 if any(j["link_status"] == "reachable" for j in s["exposed_journeys"]) else 1

    scenarios.sort(key=lambda s: (proven(s), STATUSES.index(s["status"]), s["id"]))
    for rank, scenario in enumerate(scenarios, start=1):
        scenario["priority"]["rank"] = rank


def m_covered_current(plan):
    _covered(plan)["pass_criterion"]["basis"] = "current"


def m_gap_target(plan):
    _gap(plan)["pass_criterion"]["basis"] = "target"


def m_target_without_signals(plan):
    _covered(plan)["expected_signals"] = []


def m_status_rollup(plan):
    _covered(plan)["finding"]["status"] = "gap"


def m_limited(plan):
    _gap(plan)["limited"] = True


def m_limited_missing(plan):
    sc(plan, f"{NET}/unreachable")["status"] = "not_assessable"
    _gap(plan)["finding"]["status"] = "not_assessable"


def m_id_mismatch(plan):
    _gap(plan)["id"] = f"{NET}/other"


def m_finding_id(plan):
    _gap(plan)["finding"]["id"] = _covered(plan)["id"]


def m_dup_scenario_id(plan):
    plan["scenarios"][1]["id"] = plan["scenarios"][0]["id"]


def m_handling_no_evidence(plan):
    _covered(plan)["expected_signals"][0]["evidence"] = None


def m_handling_bad_evidence(plan):
    _covered(plan)["expected_signals"][0]["evidence"] = "a.go"


def m_remediation_evidence(plan):
    next(s for s in _gap(plan)["expected_signals"] if s["source"] == "remediation")["evidence"] = "a.go:1"


def m_signal_finding(plan):
    _gap(plan)["expected_signals"][0]["finding_id"] = "x/y"


def m_signal_check_empty(plan):
    _gap(plan)["expected_signals"][0]["check"] = " "


def m_convention_evidence(plan):
    sig = _gap(plan)["expected_signals"][0]
    sig["conventions"] = [{"description": "d", "evidence": "no-line"}]


def m_covered_no_handling(plan):
    for s in _covered(plan)["expected_signals"]:
        s["source"] = "remediation"
        s["evidence"] = None


def m_unresolved_with_evidence(plan):
    target = next(t for t in _covered(plan)["targets"] if t["unresolved"])
    target["evidence"] = ["a:1"]


def m_null_evidence_resolved(plan):
    target = next(t for t in _covered(plan)["targets"] if not t["unresolved"])
    target["evidence"] = None


def m_unresolved_no_reason(plan):
    target = next(t for t in _covered(plan)["targets"] if t["unresolved"])
    target["reason"] = ""


def m_resolved_with_reason(plan):
    target = next(t for t in _covered(plan)["targets"] if not t["unresolved"])
    target["reason"] = "because"


def m_resolved_empty_evidence(plan):
    next(t for t in _covered(plan)["targets"] if not t["unresolved"])["evidence"] = []


def m_target_bad_evidence(plan):
    next(t for t in _covered(plan)["targets"] if not t["unresolved"])["evidence"] = ["go.mod"]


def m_two_primaries(plan):
    scenario = _covered(plan)
    scenario["targets"][1]["role"] = "primary"


def m_no_primary(plan):
    _covered(plan)["targets"][0]["role"] = "related"


def m_primary_wrong_id(plan):
    _covered(plan)["targets"][0]["id"] = "service:other"


def m_dup_target(plan):
    scenario = _covered(plan)
    scenario["targets"].append(copy.deepcopy(scenario["targets"][1]))


def m_unresolved_unassumed(plan):
    for item in plan["assumptions"]:
        item["scenario_ids"] = [s for s in item["scenario_ids"] if s != f"{SVC}/unavailable"]


def m_flip_reversible(plan):
    method = _gap(plan)["injection_methods"][0]
    method["reversible"] = not method["reversible"]


def m_drop_method(plan):
    _covered(plan)["injection_methods"].pop()


def m_no_method_flag(plan):
    _covered(plan)["no_injection_method"] = True


def m_flag_missing(plan):
    sc(plan, f"{SVC}/replica_lag")["no_injection_method"] = False


def m_all_irreversible_flag(plan):
    _covered(plan)["all_methods_irreversible"] = True


def m_dup_class(plan):
    scenario = sc(plan, f"{SVC}/unavailable")
    scenario["injection_methods"].append(copy.deepcopy(scenario["injection_methods"][0]))


def m_irreversible_first(plan):
    scenario = next(s for s in plan["scenarios"] if len(s["injection_methods"]) >= 2)
    scenario["injection_methods"][0]["reversible"] = False
    scenario["injection_methods"][1]["reversible"] = True


def m_mode_not_in_table(plan):
    scenario = _gap(plan)
    scenario["failure_mode"] = "brand_new"
    scenario["id"] = f"{NET}/brand_new"
    scenario["finding"]["id"] = scenario["id"]
    for s in scenario["expected_signals"]:
        s["finding_id"] = scenario["id"]


def m_method_text(plan):
    _gap(plan)["injection_methods"][0]["description"] = "tampered"


def m_proposed_with_methods(plan):
    sc(plan, f"{SVC}/replica_lag")["injection_methods"] = copy.deepcopy(_gap(plan)["injection_methods"])


def m_proposed_not_accepted(plan):
    plan["inputs"]["accepted_proposed"] = []


def m_accepted_is_vocabulary(plan):
    plan["inputs"]["accepted_proposed"].append("unavailable")


def m_skipped_is_accepted(plan):
    plan["skipped_proposed"].append(
        {"finding_id": f"{SVC}/replica_lag", "dependency_id": NET, "failure_mode": "replica_lag", "reason": None}
    )


def m_skipped_is_scenario(plan):
    plan["skipped_proposed"][0] = {
        "finding_id": _gap(plan)["id"],
        "dependency_id": NET,
        "failure_mode": "unreachable",
        "reason": None,
    }


def m_skipped_is_vocabulary(plan):
    plan["skipped_proposed"].append(
        {
            "finding_id": f"{NET}/authentication_failed",
            "dependency_id": NET,
            "failure_mode": "authentication_failed",
            "reason": None,
        }
    )


def m_skipped_id_shape(plan):
    plan["skipped_proposed"][0]["finding_id"] = "x/y"


def m_proposed_is_vocabulary(plan):
    scenario = _gap(plan)
    scenario["proposed"] = True
    scenario["injection_methods"] = []
    scenario["no_injection_method"] = True
    scenario["all_methods_irreversible"] = False


def m_unavailable_with_criticality(plan):
    plan["journey_ordering"] = {"available": False, "reason": "none supplied"}


def m_unavailable_no_reason(plan):
    plan["journey_ordering"] = {"available": False, "reason": None}
    plan["inputs"]["exposure_contract_version"] = None
    plan["inputs"]["journey_source"] = None


def m_unavailable_with_journeys(plan):
    plan["journey_ordering"] = {"available": False, "reason": "none"}
    plan["inputs"]["exposure_contract_version"] = None
    plan["inputs"]["journey_source"] = None


def m_available_with_reason(plan):
    plan["journey_ordering"]["reason"] = "x"


def m_available_without_input(plan):
    plan["inputs"]["exposure_contract_version"] = None
    plan["inputs"]["journey_source"] = None


def m_half_input(plan):
    plan["inputs"]["journey_source"] = None


def m_crit_low(plan):
    _covered(plan)["priority"]["criticality"] = "low"


def m_journey_unknown(plan):
    _covered(plan)["exposed_journeys"][0]["journey_id"] = "J9"


def m_journey_crit(plan):
    _covered(plan)["exposed_journeys"][1]["business_criticality"] = "low"


def m_journey_twice(plan):
    scenario = _covered(plan)
    scenario["exposed_journeys"][1] = copy.deepcopy(scenario["exposed_journeys"][0])


def m_links_empty(plan):
    _covered(plan)["exposed_journeys"] = []


def m_not_analyzed_with_links(plan):
    _gap(plan)["exposed_journeys"] = copy.deepcopy(_covered(plan)["exposed_journeys"])


def m_no_exposure_basis_while_available(plan):
    _gap(plan)["exposure_basis"] = "no_exposure_input"


def m_dup_journey(plan):
    plan["journeys"].append(copy.deepcopy(plan["journeys"][0]))


def m_not_analyzed_crit(plan):
    _gap(plan)["priority"]["criticality"] = "high"


def m_unavailable_scenario_links(plan):
    plan["journey_ordering"] = {"available": False, "reason": "none"}
    plan["inputs"]["exposure_contract_version"] = None
    plan["inputs"]["journey_source"] = None
    plan["journeys"] = []


def m_rank_twice(plan):
    plan["scenarios"][1]["priority"]["rank"] = 1


def m_rank_zero(plan):
    for i, s in enumerate(plan["scenarios"]):
        s["priority"]["rank"] = i


def m_rationale_empty(plan):
    plan["scenarios"][0]["priority"]["rationale"] = ""


def m_protocol_weaken(plan):
    plan["run_protocol"][0]["instruction"] = "Check the environment."


def m_protocol_reorder(plan):
    steps = plan["run_protocol"]
    steps[1], steps[2] = steps[2], steps[1]


def m_profile_cloud(plan):
    plan["environment_profile"] = {
        "supplied": False,
        "name": None,
        "cloud": "aws",
        "addressing": [],
        "do_not_touch": [],
    }


def m_profile_name(plan):
    plan["environment_profile"] = {"supplied": False, "name": "x", "cloud": None, "addressing": [], "do_not_touch": []}


def m_profile_addressing(plan):
    plan["environment_profile"] = {
        "supplied": False,
        "name": None,
        "cloud": None,
        "addressing": [{"name": "a", "value": "b"}],
        "do_not_touch": [],
    }


def m_profile_dnt(plan):
    plan["environment_profile"] = {
        "supplied": False,
        "name": None,
        "cloud": None,
        "addressing": [],
        "do_not_touch": [{"resource": "r", "reason": None}],
    }


def m_assumption_unknown(plan):
    plan["assumptions"][0]["scenario_ids"].append("nope/nope")


def m_target_relative(plan):
    plan["target"] = "repo"


def m_version(plan):
    plan["contract_version"] = "2.0.0"


def m_category_prefix(plan):
    _gap(plan)["category"] = "service"


def m_category_primary(plan):
    _covered(plan)["targets"][0]["category"] = "network"


def m_dependency_name_empty(plan):
    _gap(plan)["dependency_name"] = ""


def m_category_not_discovered(plan):
    plan["coverage"]["categories"]["network"]["status"] = "failed"


def m_category_not_run(plan):
    plan["coverage"]["categories"]["service"]["status"] = "not-run"


def m_verify_empty(plan):
    _gap(plan)["verify_steps"][0] = ""


def m_description_empty(plan):
    _gap(plan)["pass_criterion"]["description"] = ""


def _linked(plan):
    return next(s for s in plan["scenarios"] if s["exposed_journeys"])


def _unlinked(plan):
    return next(s for s in plan["scenarios"] if not s["exposed_journeys"])


def _restore(scenario, method=None):
    scenario["restore_state"] = {
        "method": method or (scenario["injection_methods"][0]["class"] if scenario["injection_methods"] else "manual"),
        "return_to_baseline": "scale back to 3",
    }


def m_baseline_skipped_with_journeys(plan):
    _linked(plan)["journey_baseline"] = {"skipped": True, "note": JOURNEY_BASELINE_SKIPPED_NOTE}


def m_baseline_note_changed(plan):
    _unlinked(plan)["journey_baseline"]["note"] = "Skip everything."


def m_restore_method_empty(plan):
    _restore(_gap(plan))
    _gap(plan)["restore_state"]["method"] = ""


def m_restore_return_blank(plan):
    _restore(_gap(plan))
    _gap(plan)["restore_state"]["return_to_baseline"] = " "


def m_restore_method_foreign(plan):
    scenario = _gap(plan)
    assert scenario["injection_methods"]
    _restore(scenario)
    scenario["restore_state"]["method"] = "format_disk"


def m_result_without_restore(plan):
    _gap(plan)["result"] = _result("not_observed", [(0, False)])


def _result(outcome, entries):
    return {"outcome": outcome, "observed_signals": [{"signal": i, "observed": o, "note": None} for i, o in entries]}


def m_pass_unobserved(plan):
    scenario = _covered(plan)
    count = len(scenario["expected_signals"])
    scenario["result"] = _result("pass", [(i, i != 0) for i in range(count)])


def m_pass_missing_entry(plan):
    _covered(plan)["result"] = _result("pass", [(0, True)])


def m_pass_no_signals(plan):
    scenario = _gap(plan)
    scenario["expected_signals"] = []
    scenario["result"] = _result("pass", [])


def m_not_observed_all_seen(plan):
    scenario = _covered(plan)
    count = len(scenario["expected_signals"])
    scenario["result"] = _result("not_observed", [(i, True) for i in range(count)])


def m_signal_out_of_range(plan):
    _covered(plan)["result"] = _result("fail", [(99, True)])


def m_signal_negative(plan):
    _covered(plan)["result"] = _result("fail", [(-1, True)])


def m_signal_twice(plan):
    _covered(plan)["result"] = _result("fail", [(0, True), (0, False)])


def m_order_not_proven(plan):
    # a proven covered scenario ahead of every gap: wrong under the status-before-proven key
    scenarios = plan["scenarios"]
    scenarios.insert(0, scenarios.pop(scenarios.index(_covered(plan))))
    for rank, scenario in enumerate(scenarios, start=1):
        scenario["priority"]["rank"] = rank


def m_swap(plan):
    _swap_first_two(plan)


RULES = [
    ("version", "$.contract_version", m_version),
    ("baseline", ".journey_baseline", m_baseline_skipped_with_journeys),
    ("baseline", ".journey_baseline", m_baseline_note_changed),
    ("restore", ".restore_state.method", m_restore_method_empty),
    ("restore", ".restore_state.return_to_baseline", m_restore_return_blank),
    ("restore", ".restore_state.method", m_restore_method_foreign),
    ("restore", ".restore_state", m_result_without_restore),
    ("target", "$.target", m_target_relative),
    ("basis", ".pass_criterion.basis", m_covered_current),
    ("basis", ".pass_criterion.basis", m_gap_target),
    ("basis", ".pass_criterion.basis", m_target_without_signals),
    ("basis", ".pass_criterion.description", m_description_empty),
    ("status", ".status", m_status_rollup),
    ("limited", ".limited", m_limited),
    ("limited", ".limited", m_limited_missing),
    ("id", ".id: must be dependency_id/failure_mode", m_id_mismatch),
    ("id", ".finding.id", m_finding_id),
    ("id", "duplicate scenario id", m_dup_scenario_id),
    ("category", ".category", m_category_prefix),
    ("category", ".targets", m_category_primary),
    ("category", ".dependency_name", m_dependency_name_empty),
    ("category", ".category", m_category_not_discovered),
    ("category", ".category", m_category_not_run),
    ("verify", ".verify_steps[0]", m_verify_empty),
    ("signals", ".evidence", m_handling_no_evidence),
    ("signals", ".evidence", m_handling_bad_evidence),
    ("signals", ".evidence", m_remediation_evidence),
    ("signals", ".finding_id", m_signal_finding),
    ("signals", ".check", m_signal_check_empty),
    ("signals", ".conventions[0].evidence", m_convention_evidence),
    ("signals", ".expected_signals", m_covered_no_handling),
    ("targets", ".evidence", m_unresolved_with_evidence),
    ("targets", ".evidence", m_null_evidence_resolved),
    ("targets", ".reason", m_unresolved_no_reason),
    ("targets", ".reason", m_resolved_with_reason),
    ("targets", ".evidence", m_resolved_empty_evidence),
    ("targets", ".evidence[0]", m_target_bad_evidence),
    ("targets", ".targets", m_two_primaries),
    ("targets", ".targets", m_no_primary),
    ("targets", ".targets", m_primary_wrong_id),
    ("targets", ".id", m_dup_target),
    ("targets", ".targets", m_unresolved_unassumed),
    ("methods", ".injection_methods", m_flip_reversible),
    ("methods", ".injection_methods", m_drop_method),
    ("methods", ".no_injection_method", m_no_method_flag),
    ("methods", ".no_injection_method", m_flag_missing),
    ("methods", ".all_methods_irreversible", m_all_irreversible_flag),
    ("methods", ".class", m_dup_class),
    ("methods", ".injection_methods[1]", m_irreversible_first),
    ("methods", ".failure_mode", m_mode_not_in_table),
    ("methods", ".injection_methods", m_method_text),
    ("methods", ".injection_methods", m_proposed_with_methods),
    ("proposed", ".proposed", m_proposed_not_accepted),
    ("proposed", "accepted_proposed", m_accepted_is_vocabulary),
    ("proposed", ".failure_mode", m_skipped_is_accepted),
    ("proposed", "so the scenario is not proposed", m_proposed_is_vocabulary),
    ("proposed", "skipped_proposed[1].failure_mode", m_skipped_is_vocabulary),
    ("proposed", ".finding_id: must be dependency_id/failure_mode", m_skipped_id_shape),
    ("proposed", "is also a scenario id", m_skipped_is_scenario),
    ("exposure", "$.journey_ordering.available", m_unavailable_with_criticality),
    ("exposure", "$.journey_ordering.reason", m_unavailable_no_reason),
    ("exposure", "$.journey_ordering.reason", m_available_with_reason),
    ("exposure", "$.journeys", m_unavailable_with_journeys),
    ("exposure", "$.journey_ordering.available", m_available_without_input),
    ("exposure", "$.inputs", m_half_input),
    ("exposure", ".priority.criticality", m_crit_low),
    ("exposure", ".journey_id", m_journey_unknown),
    ("exposure", ".business_criticality", m_journey_crit),
    ("exposure", ".journey_id", m_journey_twice),
    ("exposure", ".exposed_journeys", m_links_empty),
    ("exposure", ".exposed_journeys", m_not_analyzed_with_links),
    ("exposure", ".exposure_basis", m_no_exposure_basis_while_available),
    ("exposure", "$.journeys[", m_dup_journey),
    ("exposure", ".priority.criticality", m_not_analyzed_crit),
    ("exposure", ".exposure_basis", m_unavailable_scenario_links),
    ("exposure", ".exposed_journeys: must be empty when journey ordering", m_unavailable_scenario_links),
    ("exposure", ".priority.criticality: must be null when journey ordering", m_unavailable_scenario_links),
    ("priority", ".rank", m_rank_twice),
    ("priority", ".rank", m_rank_zero),
    ("priority", ".rationale", m_rationale_empty),
    ("priority", "$.scenarios[", m_swap),
    ("priority", "$.scenarios[0]", m_order_not_proven),
    ("protocol", "$.run_protocol[0]", m_protocol_weaken),
    ("protocol", "$.run_protocol[1]", m_protocol_reorder),
    ("profile", ".cloud", m_profile_cloud),
    ("profile", ".name", m_profile_name),
    ("profile", ".addressing", m_profile_addressing),
    ("profile", ".do_not_touch", m_profile_dnt),
    ("assumptions", ".scenario_ids[", m_assumption_unknown),
    ("result", ".outcome", m_pass_unobserved),
    ("result", ".outcome", m_pass_missing_entry),
    ("result", ".outcome", m_pass_no_signals),
    ("result", ".outcome", m_not_observed_all_seen),
    ("result", ".signal", m_signal_out_of_range),
    ("result", ".signal", m_signal_negative),
    ("result", ".signal", m_signal_twice),
]


@pytest.mark.parametrize("rule, where, mutate", RULES, ids=[f"{r}-{m.__name__}" for r, _, m in RULES])
def test_rule_is_enforced(rule, where, mutate):
    plan = base()
    mutate(plan)
    errors = check_plan(plan, load_methods())
    assert any(f": {rule}: " in line and where in line for line in errors), errors
    assert not any(line.startswith("$: schema") for line in errors), errors


def test_every_rule_in_the_checker_has_a_mutation():
    rules = {rule for rule, _, _ in RULES}
    assert rules == {
        "version",
        "target",
        "basis",
        "status",
        "limited",
        "id",
        "category",
        "verify",
        "signals",
        "targets",
        "methods",
        "proposed",
        "exposure",
        "priority",
        "protocol",
        "profile",
        "assumptions",
        "result",
        "baseline",
        "restore",
    }


DETAILS = {
    m_baseline_skipped_with_journeys: "standard value",
    m_baseline_note_changed: "standard value",
    m_restore_method_empty: "must not be empty",
    m_restore_return_blank: "must not be empty",
    m_restore_method_foreign: "is not one of the scenario's injection methods",
    m_result_without_restore: "a result needs the restore record",
    m_status_rollup: "must equal the finding status",
    m_finding_id: "must equal the scenario id",
    m_signal_finding: "is not the scenario's finding",
}


@pytest.mark.parametrize("mutate, detail", DETAILS.items(), ids=[m.__name__ for m in DETAILS])
def test_rule_detail_says_what_is_wrong(mutate, detail):
    plan = base()
    mutate(plan)
    assert any(detail in line for line in check_plan(plan, load_methods())), detail


def test_a_filled_restore_state_passes_with_and_without_a_result():
    plan = base()
    scenario = _gap(plan)
    _restore(scenario)
    assert check_plan(plan, load_methods()) == []
    scenario["result"] = _result("not_observed", [(0, False)])
    assert check_plan(plan, load_methods()) == []


def test_a_scenario_without_a_method_accepts_any_non_empty_restore_method():
    plan = base()
    scenario = sc(plan, f"{SVC}/replica_lag")
    assert scenario["no_injection_method"]
    scenario["restore_state"] = {"method": "pause the replica by hand", "return_to_baseline": "resume it"}
    assert check_plan(plan, load_methods()) == []


def test_errors_are_one_line_with_a_json_path():
    plan = base()
    m_version(plan)
    m_covered_current(plan)
    errors = check_plan(plan, load_methods())
    assert len(errors) >= 2
    for line in errors:
        assert "\n" not in line and "$." in line


def test_all_violations_are_listed_not_just_the_first():
    plan = base()
    m_version(plan)
    m_target_relative(plan)
    m_protocol_weaken(plan)
    rules = {line.split(": ")[1] for line in check_plan(plan, load_methods())}
    assert {"version", "target", "protocol"} <= rules


def test_valid_results_pass():
    plan = base()
    covered = _covered(plan)
    count = len(covered["expected_signals"])
    assert count >= 2
    _restore(covered)
    covered["result"] = _result("pass", [(i, True) for i in range(count)])
    assert check_plan(plan, load_methods()) == []
    covered["result"] = _result("not_observed", [(0, False)])
    assert check_plan(plan, load_methods()) == []
    covered["result"] = _result("fail", [(0, True)])
    assert check_plan(plan, load_methods()) == []
    covered["result"] = _result("fail", [])
    assert check_plan(plan, load_methods()) == []
    gap = _gap(plan)
    gap["expected_signals"] = []
    _restore(gap)
    gap["result"] = _result("not_observed", [])
    assert check_plan(plan, load_methods()) == []


def test_sort_order_is_the_controller_ruled_key_not_just_rank_numbers():
    # J1 reachable at critical makes the service scenarios proven; the network ones are only possible.
    plan = base()
    ids = [s["id"] for s in plan["scenarios"]]
    # status first: the network gaps lead, ahead of the proven covered service scenarios
    assert ids.index(f"{NET}/unreachable") < ids.index(f"{SVC}/unavailable")
    assert plan["scenarios"][-1]["status"] == "covered"
    # same ranks, wrong order: the superseded key (proven before status) puts proven service scenarios first
    _swap_proven_order(plan)
    errors = check_plan(plan, load_methods())
    assert any("priority" in e and "out of order" in e for e in errors)
    assert not any(".rank" in e for e in errors)


def test_sort_order_with_ties_broken_by_status_then_id():
    exposure = exposure_with([("J1", "Only", "critical")], [("J1", SVC, "reachable"), ("J1", NET, "reachable")])
    plan = make(exposure=exposure)
    assert check_plan(plan, load_methods()) == []
    plan["scenarios"].reverse()
    for rank, scenario in enumerate(plan["scenarios"], start=1):
        scenario["priority"]["rank"] = rank
    assert any(": priority: " in e for e in check_plan(plan, load_methods()))


def test_schema_errors_come_first_and_alone():
    plan = base()
    m_version(plan)  # a rule violation too
    plan["scenarios"][0]["status"] = "bogus"
    del plan["target"]
    errors = check_plan(plan, load_methods())
    assert errors and all(line.startswith("$: schema: ") for line in errors)
    assert any("'target'" in line for line in errors)


def nested_list(depth):
    value = []
    for _ in range(depth):
        value = [value]
    return value


@pytest.mark.parametrize(
    "doc",
    [
        None,
        [],
        "x",
        7,
        True,
        {},
        {"scenarios": 5},
        nested_list(2000),
        {"scenarios": nested_list(2000)},
        {"a": float("inf")},
    ],
)
def test_check_plan_never_raises(doc):
    errors = check_plan(doc, load_methods())
    assert isinstance(errors, list) and errors


def test_check_plan_survives_hostile_values_inside_a_schema_valid_plan():
    plan = base()
    plan["scenarios"][0]["id"] = "x" * 10000 + "\n" + "\u0000"
    errors = check_plan(plan, load_methods())
    assert errors and all("\n" not in line for line in errors)
    assert all(len(line) < 1500 for line in errors)  # bounded: one hostile value cannot flood an error
    assert any(line.startswith("'xxx") and "..." in line for line in errors)
    plan = base()
    plan["scenarios"][0]["id"] = "y" * 200 + "\n" + "\u0000"  # within the limit: named in full, escaped
    hostile = plan["scenarios"][0]["id"]
    errors = check_plan(plan, load_methods())
    assert all("\n" not in line for line in errors)
    assert all(repr(hostile) in line for line in errors if line.startswith("'y"))


def test_ids_over_sixty_characters_are_named_in_full_in_check_errors():
    long_id = "service:postgres-primary-with-a-long-name/authentication_failed"
    assert len(long_id) > 60
    plan = base()
    scenario = _covered(plan)
    scenario["finding"]["id"] = long_id  # must equal the scenario id: the detail names the finding id
    errors = check_plan(plan, load_methods())
    assert any(repr(long_id) in line and "must equal the scenario id" in line for line in errors), errors
    plan = base()
    _covered(plan)["id"] = long_id
    errors = check_plan(plan, load_methods())
    assert any(f"out of order: sort order puts {long_id!r}" in e or repr(long_id) in e for e in errors), errors
    assert not any("..." in e and long_id[:57] in e for e in errors)


def test_check_errors_bound_a_hostile_enum_value():
    plan = base()
    plan["scenarios"][0]["status"] = "z" * 2_000_000
    errors = check_plan(plan, load_methods())
    assert errors and all(len(line) < 1500 for line in errors)


def test_checker_does_not_mutate_its_input():
    plan = base()
    m_covered_current(plan)
    before = json.dumps(plan, sort_keys=True)
    check_plan(plan, load_methods())
    assert json.dumps(plan, sort_keys=True) == before


def test_protocol_equals_the_generators():
    assert check_plan(base(), load_methods()) == []
    plan = base()
    plan["run_protocol"] = [*copy.deepcopy(RUN_PROTOCOL)[:-1], {**RUN_PROTOCOL[-1], "title": "Changed"}]
    assert any(": protocol: " in e for e in check_plan(plan, load_methods()))


def _example_plan() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_shipped_example_exercises_what_the_published_inputs_allow():
    plan = _example_plan()
    scenarios = plan["scenarios"]
    assert {s["pass_criterion"]["basis"] for s in scenarios} == {"current", "target"}
    assert {sig["source"] for s in scenarios for sig in s["expected_signals"]} == {"handling", "remediation"}
    assert {s["status"] for s in scenarios} == {"gap", "partial", "covered"}
    assert any(t["unresolved"] for s in scenarios for t in s["targets"])
    assert {s["exposure_basis"] for s in scenarios} == {"links", "not_analyzed"}
    assert {e["link_status"] for s in scenarios for e in s["exposed_journeys"]} == {"reachable", "unresolved"}
    assert plan["skipped_proposed"] and plan["journey_ordering"]["available"]
    assert all(s["result"] is None for s in scenarios)
    assert plan["environment_profile"]["supplied"]


def test_variants_cover_what_the_published_inputs_cannot_produce():
    """not_reached, no_injection_method, not_assessable and a result record: a synthetic copy, all still valid."""
    resilience = resilience_doc()
    resilience["findings"][0]["status"] = "not_assessable"
    resilience["findings"][0]["handling"] = []
    exposure = exposure_doc()
    for link in exposure["links"]:
        if link["dependency_id"] == SVC and link["journey_id"] == "J2":
            link["status"] = "not_reached"
    plan = make(resilience, exposure, accept=["replica_lag"])
    assert check_plan(plan, load_methods()) == []
    scenarios = plan["scenarios"]
    assert any(s["no_injection_method"] and s["proposed"] for s in scenarios)
    assert any(s["limited"] and s["status"] == "not_assessable" for s in scenarios)
    assert any(e["link_status"] == "not_reached" for s in scenarios for e in s["exposed_journeys"])
    target = next(s for s in scenarios if s["expected_signals"])
    _restore(target)
    target["result"] = _result("fail", [(0, False)])
    assert check_plan(plan, load_methods()) == []


def test_a_long_scenario_id_is_named_in_full_on_the_line():
    plan = base()
    long_id = "service:" + "a" * 120 + "/unavailable"
    scenario = _gap(plan)
    scenario["id"] = long_id
    errors = check_plan(plan, load_methods())
    assert any(line.startswith(repr(long_id) + ": id: ") for line in errors)


def test_the_catch_all_line_has_no_newline(monkeypatch):
    import chaoslib.check as module

    def boom(*_):
        raise ValueError("first\nsecond")

    monkeypatch.setattr(module, "_rules", boom)
    errors = check_plan(base(), load_methods())
    assert len(errors) == 1 and "\n" not in errors[0] and errors[0].startswith("$: check: ")


def test_a_not_applicable_category_cannot_hold_a_scenario():
    plan = base()
    plan["coverage"]["categories"]["network"]["status"] = "not-applicable"
    errors = check_plan(plan, load_methods())
    assert any(": category: " in e and "coverage not-applicable" in e for e in errors), errors


@pytest.mark.parametrize("target", ["/a/../b", "/a/./b"])
def test_a_non_normalized_target_is_a_named_violation(target):
    plan = base()
    plan["target"] = target
    assert any(": target: $.target: must be normalized" in e for e in check_plan(plan, load_methods()))


def test_rank_above_its_position_is_named():
    plan = base()
    plan["scenarios"][1]["priority"]["rank"] = 5
    assert any(".rank: must be 2 (its position), got 5" in e for e in check_plan(plan, load_methods()))


def test_wrong_rank_on_the_first_scenario_is_named():
    plan = base()
    plan["scenarios"][0]["priority"]["rank"] = 7
    assert any(
        "$.scenarios[0].priority.rank: must be 1 (its position), got 7" in e for e in check_plan(plan, load_methods())
    )


def test_signal_index_equal_to_the_signal_count_is_out_of_range():
    plan = base()
    scenario = _covered(plan)
    count = len(scenario["expected_signals"])
    scenario["result"] = _result("fail", [(count, True)])
    assert any("outside expected_signals" in e for e in check_plan(plan, load_methods()))
    _restore(scenario)
    scenario["result"] = _result("fail", [(count - 1, True)])
    assert check_plan(plan, load_methods()) == []


def test_two_primaries_are_named_by_the_primary_rule_itself():
    plan = base()
    m_two_primaries(plan)
    assert any("needs exactly one primary target, got 2" in e for e in check_plan(plan, load_methods()))
    plan = base()
    m_no_primary(plan)
    assert any("needs exactly one primary target, got 0" in e for e in check_plan(plan, load_methods()))


def test_an_unresolved_target_that_is_not_last_still_needs_an_assumption():
    plan = base()
    scenario = _covered(plan)
    extra = copy.deepcopy(next(t for t in scenario["targets"] if not t["unresolved"]))
    extra.update(role="related", id="service:zzz-resolved")
    scenario["targets"].append(extra)
    assert not scenario["targets"][-1]["unresolved"] and any(t["unresolved"] for t in scenario["targets"][:-1])
    for item in plan["assumptions"]:
        item["scenario_ids"] = [s for s in item["scenario_ids"] if s != scenario["id"]]
    assert any(
        "has an unresolved target but no assumption names this scenario" in e for e in check_plan(plan, load_methods())
    )


def _mixed_plan():
    resilience = resilience_doc()
    resilience["findings"] = [finding(SVC, "authentication_failed", "gap", signals=[("log", "a log line")])]
    resilience["assumptions"] = []
    return make(resilience)


def test_mixed_reversible_and_irreversible_methods_are_not_all_irreversible():
    plan = _mixed_plan()
    methods = plan["scenarios"][0]["injection_methods"]
    assert any(m["reversible"] for m in methods) and any(not m["reversible"] for m in methods)
    assert plan["scenarios"][0]["all_methods_irreversible"] is False
    assert check_plan(plan, load_methods()) == []
    plan["scenarios"][0]["all_methods_irreversible"] = True
    assert any(".all_methods_irreversible: must be true exactly when" in e for e in check_plan(plan, load_methods()))


def test_a_covered_scenario_with_mixed_signal_sources_is_valid():
    plan = base()
    scenario = _covered(plan)
    extra = copy.deepcopy(scenario["expected_signals"][0])
    extra.update(source="remediation", evidence=None)
    scenario["expected_signals"].append(extra)
    assert {s["source"] for s in scenario["expected_signals"]} == {"handling", "remediation"}
    assert check_plan(plan, load_methods()) == []


def test_a_scenario_wrongly_gap_is_named():
    plan = base()
    scenario = _covered(plan)
    scenario["status"] = "gap"
    assert any(".status: must equal the finding status covered, got gap" in e for e in check_plan(plan, load_methods()))


def test_whitespace_only_reason_for_unavailable_ordering_is_rejected():
    plan = base()
    m_unavailable_with_journeys(plan)
    plan["journeys"] = []
    plan["journey_ordering"]["reason"] = "   "
    for scenario in plan["scenarios"]:
        scenario.update(exposure_basis="no_exposure_input", exposed_journeys=[])
        scenario["priority"]["criticality"] = None
    assert any("$.journey_ordering.reason: must say why" in e for e in check_plan(plan, load_methods()))


def test_empty_string_profile_fields_are_rejected_when_not_supplied():
    plan = base()
    plan["environment_profile"] = {"supplied": False, "name": "", "cloud": "", "addressing": [], "do_not_touch": []}
    errors = check_plan(plan, load_methods())
    assert any("environment_profile.name: must be null" in e for e in errors)
    assert any("environment_profile.cloud: must be null" in e for e in errors)


def test_dependency_id_prefix_case_matters():
    plan = base()
    scenario = _gap(plan)
    scenario["dependency_id"] = "Network:postgres-5432"
    scenario["id"] = "Network:postgres-5432/unreachable"
    errors = check_plan(plan, load_methods())
    assert any(": category: " in e and "dependency id prefix 'Network'" in e for e in errors)


def test_remediation_signal_with_empty_string_evidence_is_rejected():
    plan = base()
    signal = next(s for s in _gap(plan)["expected_signals"] if s["source"] == "remediation")
    signal["evidence"] = ""
    assert any("a remediation signal has no evidence" in e for e in check_plan(plan, load_methods()))


def test_partial_links_check_the_criticality_over_all_journeys():
    # J1 critical has no link for the dependency; its only link is to the low journey J2
    exposure = exposure_with([("J1", "Checkout", "critical"), ("J2", "Browse", "low")], [("J2", SVC, "reachable")])
    plan = make(exposure=exposure)
    scenario = sc(plan, f"{SVC}/unavailable")
    assert scenario["priority"]["criticality"] == "critical"
    assert check_plan(plan, load_methods()) == []
    scenario["priority"]["criticality"] = "low"  # the pre-fix value: "low, proven by a reachable link"
    errors = check_plan(plan, load_methods())
    assert any(
        "exposure" in e and "must be critical, the highest among all journeys" in e and "$.scenarios[" in e
        for e in errors
    ), errors


def test_schema_validator_bounds_echoed_hostile_values():
    from chaoslib.schema import validate

    schema = {"type": "object", "properties": {"a": {"enum": ["x"]}}, "additionalProperties": False}
    errors = validate({"a": "y" * 2_000_000, "k" * 2_000_000: 1}, schema)
    assert len(errors) == 2 and all(len(line) < 1000 for line in errors)
    assert validate({"a": "y"}, schema) == ["$.a: 'y' not in enum ['x']"]  # short values are echoed unchanged

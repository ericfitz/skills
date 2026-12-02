"""Build a chaos plan from the reader outputs. Pure: no file access, no repository access, no credential values."""

import copy

from chaoslib.cli import ChaosError
from chaoslib.inputs import CATEGORIES, CRITICALITIES, STATUSES, is_file_line
from chaoslib.methods import methods_for
from chaoslib.protocol import RUN_PROTOCOL

CONTRACT_VERSION = "1.0.0"
NO_EXPOSURE_REASON = "No exposure contract was supplied; scenarios are ordered by status alone."
UNRESOLVED_MISSING = "not in the synthesis inventory; its category may not have been discovered"
UNRESOLVED_NO_EVIDENCE = "the synthesis inventory cites no file:line for it"
JOURNEY_BASELINE_SKIPPED_NOTE = (
    "No exposed journeys are listed for this scenario, so the journey run is skipped at baseline and under "
    "the fault; judge by the expected signals alone."
)
_UNAVAILABLE_STATES = ("failed", "not-run")
_NO_NAMES: list[str] = []  # read-only default; never mutated
_CHECKS = {
    "metric": "The metric changes as described.",
    "alarm": "The alarm fires, and clears after restore.",
    "log": "A log entry matching the description appears.",
    "behavior": "The system behaves as described.",
}
_PASS_TARGET = (
    "Pass when every expected signal is observed while the fault is active and recovery is verified after restore."
)
_PASS_CURRENT = (
    "Record what is observed while the fault is active. Signals whose source is remediation are target state "
    "and are not expected until the remediation is done; run this scenario again after remediation, when every "
    "expected signal must be observed."
)
_PASS_LIMITED = (
    "Record what is observed while the fault is active. The finding was not assessable, so this run documents "
    "behavior only."
)


_QUOTE_LIMIT = 300  # ids are named in full up to this length, like the readers do


def _quote(value: object) -> str:
    text = value if isinstance(value, str) else str(value)
    return repr(text if len(text) <= _QUOTE_LIMIT else text[: _QUOTE_LIMIT - 3] + "...")


def _status_index(status: object) -> int:
    if not isinstance(status, str) or status not in STATUSES:
        raise ChaosError(f"generate: status {_quote(status)} is not one of {', '.join(STATUSES)}")
    return STATUSES.index(status)


def basis_for(status: str) -> str:
    """target when the handling exists today (covered); current for every other status."""
    return "target" if _status_index(status) == STATUSES.index("covered") else "current"


def proven_rank(scenario: dict) -> int:
    top = scenario["priority"]["criticality"]
    exposed = scenario["exposed_journeys"]
    return 0 if any(j["business_criticality"] == top and j["link_status"] == "reachable" for j in exposed) else 1


def sort_key(scenario: dict) -> tuple:
    """(criticality index, null last; status index; proven index; id); proven = reachable link at top criticality."""
    top = scenario["priority"]["criticality"]
    crit = len(CRITICALITIES) if top is None else CRITICALITIES.index(top)
    return (crit, _status_index(scenario["status"]), proven_rank(scenario), scenario["id"])


def _check_findings(findings: list[dict]) -> None:
    """Reject what the reader cannot: a duplicate finding id, or a dependency id whose prefix is not its category."""
    seen: set[str] = set()
    for found in findings:
        if found["id"] in seen:
            raise ChaosError(f"generate: duplicate finding id {_quote(found['id'])}")
        seen.add(found["id"])
        prefix = found["dependency_id"].split(":", 1)[0]
        if prefix not in CATEGORIES or prefix != found["category"]:
            raise ChaosError(
                f"generate: finding {_quote(found['id'])}: dependency id prefix {_quote(prefix)} "
                f"must be its category {_quote(found['category'])}, one of {', '.join(CATEGORIES)} (not package)"
            )


def _check_accept(accept: object, table: dict, findings: list[dict]) -> list[str]:
    if not isinstance(accept, list):
        raise ChaosError(f"generate: accept_proposed must be a list of failure-mode names, got {type(accept).__name__}")
    for name in accept:
        if not isinstance(name, str):
            raise ChaosError(f"generate: accept_proposed must contain only strings, got {type(name).__name__}")
    proposed_modes = {f["failure_mode"] for f in findings if f["proposed"]}
    for name in sorted(set(accept)):
        if name in table["modes"]:
            raise ChaosError(
                f"generate: {name!r} is a vocabulary failure mode, not a proposed one; it needs no acceptance"
            )
        if name not in proposed_modes:
            raise ChaosError(f"generate: {name!r} matches no proposed finding in the resilience input")
    return sorted(set(accept))


def _signals(found: dict, mode: str) -> list[dict]:
    signals = []
    for item in found["handling"]:
        kind = item["kind"] if item["kind"] in ("metric", "log", "alarm") else "behavior"
        signals.append(
            {
                "kind": kind,
                "description": item["description"]
                or f"The existing {item['kind']} handling takes effect under {mode}.",
                "check": _CHECKS[kind],
                "conventions": [],
                "source": "handling",
                "evidence": item["evidence"],
                "finding_id": found["id"],
            }
        )
    for sig in found["signals"]:
        signals.append(
            {
                "kind": sig["kind"],
                "description": sig["description"],
                "check": _CHECKS[sig["kind"]],
                "conventions": copy.deepcopy(sig["conventions"]),
                "source": "remediation",
                "evidence": None,
                "finding_id": found["id"],
            }
        )
    return signals


def _target(role: str, dep_id: str, dep: dict | None, fallback: dict | None) -> dict:
    """A target entry; fallback supplies name and category for an id the inventory lacks."""
    evidence = [e for e in dep["evidence"] if is_file_line(e)] if dep else []
    if dep is None:
        reason = UNRESOLVED_MISSING
    elif not evidence:
        reason = UNRESOLVED_NO_EVIDENCE
    else:
        reason = None
    source = dep or fallback
    return {
        "id": dep_id,
        "role": role,
        "category": source["category"],
        "name": source["name"],
        "descriptor": copy.deepcopy(dep["descriptor"]) if dep else [],
        "evidence": evidence or None,
        "unresolved": reason is not None,
        "reason": reason,
    }


def _targets(found: dict, dependencies: dict[str, dict]) -> list[dict]:
    dep_id = found["dependency_id"]
    fallback = {"category": found["category"], "name": found["dependency_name"]}
    targets = [_target("primary", dep_id, dependencies.get(dep_id), fallback)]
    seen = {dep_id}
    primary = dependencies.get(dep_id)
    for rel in primary["related_ids"] if primary else []:
        prefix = rel.split(":", 1)[0] if ":" in rel else ""
        if prefix not in CATEGORIES or rel in seen:
            continue
        seen.add(rel)
        targets.append(_target("related", rel, dependencies.get(rel), {"category": prefix, "name": None}))
    return targets


def _exposure(dep_id: str, exposure: dict | None) -> tuple[str, list[dict], str | None]:
    if exposure is None:
        return "no_exposure_input", [], None
    order = {j["id"]: i for i, j in enumerate(exposure["journeys"])}
    crit = {j["id"]: j["business_criticality"] for j in exposure["journeys"]}
    links = sorted(
        (lk for lk in exposure["links"] if lk["dependency_id"] == dep_id), key=lambda lk: order[lk["journey_id"]]
    )
    top = _top(list(crit.values()))  # a journey with no link for this dependency is possibly exposed to it
    if links:
        exposed = [
            {
                "journey_id": lk["journey_id"],
                "business_criticality": crit[lk["journey_id"]],
                "link_status": lk["status"],
            }
            for lk in links
        ]
        return "links", exposed, top
    return "not_analyzed", [], top


def _top(criticalities: list[str]) -> str | None:
    return min(criticalities, key=CRITICALITIES.index) if criticalities else None


def rationale_for(basis: str, criticality: str | None, proven: int, status: str, unlinked: int = 0) -> str:
    """The generator's rationale text; the checker recomputes it so a plan cannot claim proven against its links."""
    if basis == "no_exposure_input":
        where = "journey ordering unavailable"
    elif criticality is None:
        where = "no journeys in the exposure contract"
    elif proven == 0:
        where = f"criticality {criticality}, proven by a reachable link"
    else:
        where = f"criticality {criticality}, only possible (no reachable link at that criticality)"
    text = f"{where}; status {status}"
    if basis == "not_analyzed":
        text += "; possibly exposed to every journey (no exposure link for this dependency)"
    elif unlinked:
        text += f"; {unlinked} journey(s) with no exposure link for this dependency are counted as possibly exposed"
    return text + "."


def pass_description_for(basis: str, limited: bool) -> str:
    return _PASS_TARGET if basis == "target" else (_PASS_LIMITED if limited else _PASS_CURRENT)


def verify_steps_for(has_exposed_journeys: bool) -> list[str]:
    return [
        "Confirm every expected signal has returned to its baseline state.",
        "Run each exposed journey and confirm it succeeds."
        if has_exposed_journeys
        else "Exercise the dependent component's normal request path and confirm it succeeds.",
        "If recovery cannot be verified, stop and tell the user.",
    ]


def journey_baseline_for(has_exposed_journeys: bool) -> dict:
    """{"skipped": False, "note": None} or {"skipped": True, "note": JOURNEY_BASELINE_SKIPPED_NOTE}"""
    if has_exposed_journeys:
        return {"skipped": False, "note": None}
    return {"skipped": True, "note": JOURNEY_BASELINE_SKIPPED_NOTE}


def category_limitation(category: str, state: str) -> dict:
    """The assumption recorded for a failed or not-run category; the checker requires it."""
    return {
        "claim": (
            f"No scenarios exist for category {category!r}: its discovery state is {state}. "
            "This is not a statement that nothing in it needs testing."
        ),
        "why_unconfirmed": (
            "The resilience analysis did not complete for this category, so its dependencies were not assessed."
        ),
        "scenario_ids": [],
    }


def _scenario(found: dict, dependencies: dict, exposure: dict | None, table: dict) -> dict:
    mode = found["failure_mode"]
    proposed = found["proposed"]
    methods = [] if proposed else methods_for(table, mode)
    status = found["status"]
    _status_index(status)
    limited = status == "not_assessable"
    signals = _signals(found, mode)
    basis = basis_for(status)
    description = pass_description_for(basis, limited)
    exposure_basis, exposed, criticality = _exposure(found["dependency_id"], exposure)
    scenario = {
        "id": f"{found['dependency_id']}/{mode}",
        "dependency_id": found["dependency_id"],
        "dependency_name": found["dependency_name"],
        "failure_mode": mode,
        "category": found["category"],
        "proposed": proposed,
        "limited": limited,
        "no_injection_method": not methods,
        "all_methods_irreversible": bool(methods) and not any(m["reversible"] for m in methods),
        "finding": {"id": found["id"], "status": found["status"], "confidence": found["confidence"]},
        "status": status,
        "targets": _targets(found, dependencies),
        "injection_methods": copy.deepcopy(methods),
        "exposure_basis": exposure_basis,
        "exposed_journeys": exposed,
        "expected_signals": signals,
        "pass_criterion": {"basis": basis, "description": description},
        "verify_steps": verify_steps_for(bool(exposed)),
        "journey_baseline": journey_baseline_for(bool(exposed)),
        "priority": {"rank": 0, "criticality": criticality, "rationale": ""},
        "restore_state": None,
        "result": None,
    }
    unlinked = len(exposure["journeys"]) - len(exposed) if exposure is not None else 0
    scenario["priority"]["rationale"] = rationale_for(
        exposure_basis, criticality, proven_rank(scenario), status, unlinked
    )
    return scenario


def _assumptions(scenarios: list[dict], resilience: dict) -> list[dict]:
    ids = {s["id"] for s in scenarios}
    by_target: dict[tuple[str, str], set[str]] = {}
    for sc in scenarios:
        for target in sc["targets"]:
            if target["unresolved"]:
                by_target.setdefault((target["id"], target["reason"]), set()).add(sc["id"])
    result = [
        {
            "claim": f"The target {target_id} could not be located from the discovery output.",
            "why_unconfirmed": reason,
            "scenario_ids": sorted(sc_ids),
        }
        for (target_id, reason), sc_ids in sorted(by_target.items())
    ]
    for item in resilience["assumptions"]:
        result.append(
            {
                "claim": item["claim"],
                "why_unconfirmed": item["why_unconfirmed"],
                "scenario_ids": sorted(set(item["finding_ids"]) & ids),
            }
        )
    for category in CATEGORIES:
        state = resilience["categories"][category]
        if state in _UNAVAILABLE_STATES:
            result.append(category_limitation(category, state))
    return result


def build_plan(
    resilience: dict,
    synthesis: dict,
    exposure: dict | None,
    profile: dict | None,
    table: dict,
    accept_proposed: list[str] = _NO_NAMES,
) -> dict:
    """The chaos-plan document, every result null. Raises ChaosError on vocabulary drift or bad acceptance names."""
    _check_findings(resilience["findings"])
    # Validated against every finding, before the category filter: a name whose only finding sits in a failed or
    # not-run category is recorded in inputs.accepted_proposed but yields no scenario (the category limitation applies).
    accepted = _check_accept(accept_proposed, table, resilience["findings"])
    for found in resilience["findings"]:
        state = resilience["categories"][found["category"]]
        if state not in _UNAVAILABLE_STATES and state != "discovered":
            raise ChaosError(
                f"resilience: finding {_quote(found['id'])}: category {_quote(found['category'])} has coverage "
                f"state {_quote(state)}, yet it has a finding; the resilience contract is inconsistent"
            )
    findings = [f for f in resilience["findings"] if resilience["categories"][f["category"]] not in _UNAVAILABLE_STATES]
    scenarios, skipped = [], []
    for found in sorted(findings, key=lambda f: f["id"]):
        dep_id, mode = found["dependency_id"], found["failure_mode"]
        in_table = mode in table["modes"]
        if found["proposed"]:
            if in_table:
                raise ChaosError(f"generate: proposed finding {dep_id}/{mode} uses a vocabulary mode {mode!r}")
            if mode not in accepted:
                skipped.append(
                    {
                        "finding_id": found["id"],
                        "dependency_id": dep_id,
                        "failure_mode": mode,
                        "reason": found["proposed_reason"],
                    }
                )
                continue
        elif not in_table:
            raise ChaosError(
                f"generate: failure mode {mode!r} (finding {dep_id}/{mode}) is not in the injection-method table"
            )
        scenarios.append(_scenario(found, synthesis["dependencies"], exposure, table))
    scenarios.sort(key=sort_key)
    for rank, sc in enumerate(scenarios, start=1):
        sc["priority"]["rank"] = rank
    if exposure is None:
        ordering = {"available": False, "reason": NO_EXPOSURE_REASON}
    else:
        ordering = {"available": True, "reason": None}
    return {
        "contract_version": CONTRACT_VERSION,
        "target": resilience["target"],
        "ref": copy.deepcopy(resilience["ref"]),
        "inputs": {
            "resilience_contract_version": resilience["contract_version"],
            "synthesis_contract_version": synthesis["contract_version"],
            "exposure_contract_version": None if exposure is None else exposure["contract_version"],
            "journey_source": None if exposure is None else exposure["journey_source"],
            "accepted_proposed": accepted,
        },
        "journey_ordering": ordering,
        "environment_profile": copy.deepcopy(profile)
        if profile is not None
        else {"supplied": False, "name": None, "cloud": None, "addressing": [], "do_not_touch": []},
        "run_protocol": copy.deepcopy(RUN_PROTOCOL),
        "coverage": {"categories": {c: {"status": resilience["categories"][c]} for c in CATEGORIES}},
        "journeys": [] if exposure is None else copy.deepcopy(exposure["journeys"]),
        "scenarios": scenarios,
        "skipped_proposed": sorted(skipped, key=lambda s: s["finding_id"]),
        "assumptions": _assumptions(scenarios, resilience),
    }

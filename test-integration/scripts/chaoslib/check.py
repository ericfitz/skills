"""Check a chaos plan: the schema first, then the cross-field rules the schema cannot express.

Runs on the generator's output and on any hand-edited plan. Pure: no file access. Never raises.
"""

import os

from chaoslib.generate import (
    CONTRACT_VERSION,
    JOURNEY_BASELINE_SKIPPED_NOTE,
    category_limitation,
    journey_baseline_for,
    pass_description_for,
    proven_rank,
    rationale_for,
    sort_key,
    verify_steps_for,
)
from chaoslib.inputs import CRITICALITIES, has_dot_segments, is_file_line
from chaoslib.methods import methods_for
from chaoslib.protocol import RUN_PROTOCOL
from chaoslib.schema import load_schema, validate

_LIMIT = 300  # ids, paths and values are named in full up to this length; beyond it one value cannot flood an error


def _show(value: object) -> str:
    text = repr(value)
    return text if len(text) <= _LIMIT else text[: _LIMIT - 3] + "..."


def _nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _top(criticalities: list[str]) -> str | None:
    return min(criticalities, key=CRITICALITIES.index) if criticalities else None


class _Errors:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def add(self, owner: str, rule: str, path: str, detail: str) -> None:
        who = owner if owner == "$" else _show(owner)  # named in full up to _LIMIT, on one line
        self.lines.append(f"{who}: {rule}: {path}: {detail}")


def _check_top(plan: dict, scenarios: list[dict], table: dict, out: _Errors) -> None:
    if plan["contract_version"] != CONTRACT_VERSION:
        out.add(
            "$", "version", "$.contract_version", f"must be {CONTRACT_VERSION!r}, got {_show(plan['contract_version'])}"
        )
    if not plan["target"] or not os.path.isabs(plan["target"]):
        out.add("$", "target", "$.target", f"must be an absolute path, got {_show(plan['target'])}")
    elif has_dot_segments(plan["target"]):
        out.add("$", "target", "$.target", f"must be normalized, without '.' or '..' segments: {_show(plan['target'])}")
    protocol = plan["run_protocol"]  # the schema fixes its length at six
    for i, (step, expected) in enumerate(zip(protocol, RUN_PROTOCOL, strict=False)):
        if step != expected:
            out.add(
                "$",
                "protocol",
                f"$.run_protocol[{i}]",
                f"must be the standard step {expected['step']} ({expected['id']})",
            )

    inputs, ordering = plan["inputs"], plan["journey_ordering"]
    no_exposure = inputs["exposure_contract_version"] is None and inputs["journey_source"] is None
    if (inputs["exposure_contract_version"] is None) != (inputs["journey_source"] is None):
        out.add(
            "$", "exposure", "$.inputs", "exposure_contract_version and journey_source must both be null or both set"
        )
    if ordering["available"] and ordering["reason"] is not None:
        out.add("$", "exposure", "$.journey_ordering.reason", "must be null when journey ordering is available")
    if not ordering["available"]:
        if not _nonempty(ordering["reason"]):
            out.add("$", "exposure", "$.journey_ordering.reason", "must say why ordering is unavailable")
        if plan["journeys"]:
            out.add("$", "exposure", "$.journeys", "must be empty when journey ordering is unavailable")
    if ordering["available"] == no_exposure:
        out.add(
            "$", "exposure", "$.journey_ordering.available", "must be false exactly when no exposure input was recorded"
        )
    seen: set[str] = set()
    for i, journey in enumerate(plan["journeys"]):
        if journey["id"] in seen:
            out.add("$", "exposure", f"$.journeys[{i}].id", f"duplicate journey id {_show(journey['id'])}")
        seen.add(journey["id"])

    profile = plan["environment_profile"]
    if not profile["supplied"]:
        for key in ("name", "cloud"):
            if profile[key] is not None:
                out.add(
                    "$", "profile", f"$.environment_profile.{key}", "must be null when the profile was not supplied"
                )
        for key in ("addressing", "do_not_touch"):
            if profile[key]:
                out.add(
                    "$", "profile", f"$.environment_profile.{key}", "must be empty when the profile was not supplied"
                )

    claims = {item["claim"] for item in plan["assumptions"]}
    for category, entry in plan["coverage"]["categories"].items():
        state = entry["status"]
        if state in ("failed", "not-run") and category_limitation(category, state)["claim"] not in claims:
            out.add(
                "$",
                "assumptions",
                "$.assumptions",
                f"category {category} has coverage {state}, so an assumption must state that no scenarios exist "
                "for it and that this does not mean nothing needs testing",
            )

    ids = {sc["id"] for sc in scenarios}
    accepted = set(inputs["accepted_proposed"])
    for i, mode in enumerate(inputs["accepted_proposed"]):
        if mode in table["modes"]:
            out.add(
                "$",
                "proposed",
                f"$.inputs.accepted_proposed[{i}]",
                f"{_show(mode)} is a vocabulary mode, not a proposed one",
            )
    for i, skipped in enumerate(plan["skipped_proposed"]):
        path = f"$.skipped_proposed[{i}]"
        if skipped["failure_mode"] in accepted:
            out.add(
                "$",
                "proposed",
                f"{path}.failure_mode",
                f"{_show(skipped['failure_mode'])} is accepted, so it must not be skipped",
            )
        if skipped["finding_id"] in ids:
            out.add("$", "proposed", f"{path}.finding_id", f"{_show(skipped['finding_id'])} is also a scenario id")
        if skipped["finding_id"] != f"{skipped['dependency_id']}/{skipped['failure_mode']}":
            out.add("$", "proposed", f"{path}.finding_id", "must be dependency_id/failure_mode")
        if skipped["failure_mode"] in table["modes"]:
            out.add("$", "proposed", f"{path}.failure_mode", "is a vocabulary mode, not a proposed one")
    for i, item in enumerate(plan["assumptions"]):
        for j, sid in enumerate(item["scenario_ids"]):
            if sid not in ids:
                out.add(
                    "$", "assumptions", f"$.assumptions[{i}].scenario_ids[{j}]", f"{_show(sid)} is not a scenario id"
                )


def _check_identity(sc: dict, path: str, plan: dict, out: _Errors) -> None:
    sid = sc["id"]
    if sid != f"{sc['dependency_id']}/{sc['failure_mode']}":
        out.add(sid, "id", f"{path}.id", "must be dependency_id/failure_mode")
    if sc["finding"]["id"] != sid:
        out.add(sid, "id", f"{path}.finding.id", f"{_show(sc['finding']['id'])} must equal the scenario id")
    prefix = sc["dependency_id"].split(":", 1)[0]
    if prefix != sc["category"]:
        out.add(
            sid,
            "category",
            f"{path}.category",
            f"dependency id prefix {_show(prefix)} must equal the category {_show(sc['category'])}",
        )
    if not _nonempty(sc["dependency_name"]):
        out.add(sid, "category", f"{path}.dependency_name", "must not be empty")
    state = plan["coverage"]["categories"][sc["category"]]["status"]
    if state != "discovered":
        out.add(
            sid,
            "category",
            f"{path}.category",
            f"category {sc['category']} has coverage {state}; only a discovered category yields scenarios",
        )

    if sc["status"] != sc["finding"]["status"]:
        out.add(
            sid,
            "status",
            f"{path}.status",
            f"must equal the finding status {sc['finding']['status']}, got {sc['status']}",
        )
    if sc["limited"] != (sc["status"] == "not_assessable"):
        out.add(sid, "limited", f"{path}.limited", "must be true exactly when status is not_assessable")
    covered = sc["status"] == "covered"
    basis = sc["pass_criterion"]["basis"]
    if (basis == "target") != covered:
        out.add(
            sid,
            "basis",
            f"{path}.pass_criterion.basis",
            f"must be target exactly when status is covered, got {basis} with status {sc['status']}",
        )
    if basis == "target" and not sc["expected_signals"]:
        out.add(sid, "basis", f"{path}.pass_criterion.basis", "a target basis needs at least one expected signal")
    description = sc["pass_criterion"]["description"]
    if not _nonempty(description):
        out.add(sid, "basis", f"{path}.pass_criterion.description", "must not be empty")
    elif description != pass_description_for(basis, sc["limited"]):
        out.add(
            sid,
            "basis",
            f"{path}.pass_criterion.description",
            "must be the standard text for this basis and limited flag (a hand edit may not change the criterion)",
        )
    steps = sc["verify_steps"]
    for i, step in enumerate(steps):
        if not _nonempty(step):
            out.add(sid, "verify", f"{path}.verify_steps[{i}]", "must not be empty")
    if all(_nonempty(step) for step in steps) and steps != verify_steps_for(bool(sc["exposed_journeys"])):
        out.add(
            sid,
            "verify",
            f"{path}.verify_steps",
            "must be the standard steps for whether the scenario has exposed journeys",
        )


def _check_signals(sc: dict, path: str, out: _Errors) -> None:
    sid = sc["id"]
    finding_id = sc["finding"]["id"]
    for i, sig in enumerate(sc["expected_signals"]):
        where = f"{path}.expected_signals[{i}]"
        if sig["source"] == "handling" and not (isinstance(sig["evidence"], str) and is_file_line(sig["evidence"])):
            out.add(sid, "signals", f"{where}.evidence", "a handling signal needs file:line evidence")
        if sig["source"] == "remediation" and sig["evidence"] is not None:
            out.add(sid, "signals", f"{where}.evidence", "a remediation signal has no evidence (it is target state)")
        if sig["finding_id"] != finding_id:
            out.add(sid, "signals", f"{where}.finding_id", f"{_show(sig['finding_id'])} is not the scenario's finding")
        if not _nonempty(sig["check"]):
            out.add(sid, "signals", f"{where}.check", "must not be empty")
        for j, conv in enumerate(sig["conventions"]):
            if not is_file_line(conv["evidence"]):
                out.add(
                    sid,
                    "signals",
                    f"{where}.conventions[{j}].evidence",
                    f"must be file:line, got {_show(conv['evidence'])}",
                )
    if sc["status"] == "covered" and not any(s["source"] == "handling" for s in sc["expected_signals"]):
        out.add(sid, "signals", f"{path}.expected_signals", "a covered scenario needs at least one handling signal")


def _check_targets(sc: dict, path: str, assumed: set[str], out: _Errors) -> None:
    sid = sc["id"]
    primaries = [t for t in sc["targets"] if t["role"] == "primary"]
    if len(primaries) != 1:
        out.add(sid, "targets", f"{path}.targets", f"needs exactly one primary target, got {len(primaries)}")
    for t in primaries:
        if t["id"] != sc["dependency_id"]:
            out.add(
                sid,
                "targets",
                f"{path}.targets",
                f"the primary target {_show(t['id'])} must be the dependency {_show(sc['dependency_id'])}",
            )
        if t["category"] != sc["category"]:
            out.add(
                sid,
                "category",
                f"{path}.targets",
                f"the primary target's category {t['category']} must equal the scenario category {sc['category']}",
            )
    seen: set[str] = set()
    any_unresolved = False
    for i, t in enumerate(sc["targets"]):
        where = f"{path}.targets[{i}]"
        if t["id"] in seen:
            out.add(sid, "targets", f"{where}.id", f"duplicate target id {_show(t['id'])}")
        seen.add(t["id"])
        has_reason = _nonempty(t["reason"])
        if t["unresolved"] != (t["evidence"] is None):
            out.add(sid, "targets", f"{where}.evidence", "evidence must be null exactly when the target is unresolved")
        if t["unresolved"] != has_reason:
            out.add(
                sid,
                "targets",
                f"{where}.reason",
                "reason must be a non-empty string exactly when the target is unresolved",
            )
        if t["evidence"] is not None:
            if not t["evidence"]:
                out.add(sid, "targets", f"{where}.evidence", "a resolved target needs at least one file:line entry")
            for j, item in enumerate(t["evidence"]):
                if not is_file_line(item):
                    out.add(sid, "targets", f"{where}.evidence[{j}]", f"must be file:line, got {_show(item)}")
        any_unresolved = any_unresolved or t["unresolved"]
    if any_unresolved and sid not in assumed:
        out.add(sid, "targets", f"{path}.targets", "has an unresolved target but no assumption names this scenario")


def _check_methods(sc: dict, path: str, table: dict, out: _Errors) -> None:
    sid = sc["id"]
    methods = sc["injection_methods"]
    if sc["no_injection_method"] != (not methods):
        out.add(sid, "methods", f"{path}.no_injection_method", "must be true exactly when injection_methods is empty")
    if sc["all_methods_irreversible"] != (bool(methods) and not any(m["reversible"] for m in methods)):
        out.add(
            sid,
            "methods",
            f"{path}.all_methods_irreversible",
            "must be true exactly when there are methods and none is reversible",
        )
    seen: set[str] = set()
    irreversible = False
    for i, m in enumerate(methods):
        if m["class"] in seen:
            out.add(sid, "methods", f"{path}.injection_methods[{i}].class", f"duplicate class {_show(m['class'])}")
        seen.add(m["class"])
        if m["reversible"] and irreversible:
            out.add(
                sid,
                "methods",
                f"{path}.injection_methods[{i}]",
                "a reversible method must precede every irreversible one",
            )
        irreversible = irreversible or not m["reversible"]
    mode = sc["failure_mode"]
    if sc["proposed"]:
        if methods:
            out.add(sid, "methods", f"{path}.injection_methods", "a proposed mode has no injection methods")
        if mode in table["modes"]:
            out.add(
                sid,
                "proposed",
                f"{path}.failure_mode",
                f"{_show(mode)} is a vocabulary mode, so the scenario is not proposed",
            )
    elif mode not in table["modes"]:
        out.add(sid, "methods", f"{path}.failure_mode", f"{_show(mode)} is not in the injection-method table")
    elif methods != methods_for(table, mode):
        out.add(
            sid, "methods", f"{path}.injection_methods", "must equal the table's methods for the mode, reversible first"
        )


def _check_exposure(sc: dict, path: str, plan: dict, out: _Errors) -> None:
    sid = sc["id"]
    basis, exposed = sc["exposure_basis"], sc["exposed_journeys"]
    criticality = sc["priority"]["criticality"]
    journeys = {j["id"]: j["business_criticality"] for j in plan["journeys"]}
    if sc["proposed"] and sc["failure_mode"] not in plan["inputs"]["accepted_proposed"]:
        out.add(sid, "proposed", f"{path}.proposed", "a proposed scenario's mode must be in inputs.accepted_proposed")
    if not plan["journey_ordering"]["available"]:
        if basis != "no_exposure_input":
            out.add(
                sid,
                "exposure",
                f"{path}.exposure_basis",
                "must be no_exposure_input when journey ordering is unavailable",
            )
        if exposed:
            out.add(sid, "exposure", f"{path}.exposed_journeys", "must be empty when journey ordering is unavailable")
        if criticality is not None:
            out.add(
                sid, "exposure", f"{path}.priority.criticality", "must be null when journey ordering is unavailable"
            )
        return
    if basis == "no_exposure_input":
        out.add(sid, "exposure", f"{path}.exposure_basis", "no_exposure_input contradicts available journey ordering")
    if (basis == "links") != bool(exposed):
        out.add(sid, "exposure", f"{path}.exposed_journeys", "must be non-empty exactly when exposure_basis is links")
    seen: set[str] = set()
    for i, entry in enumerate(exposed):
        where = f"{path}.exposed_journeys[{i}]"
        if entry["journey_id"] not in journeys:
            out.add(sid, "exposure", f"{where}.journey_id", f"{_show(entry['journey_id'])} is not in journeys[]")
        elif journeys[entry["journey_id"]] != entry["business_criticality"]:
            out.add(
                sid,
                "exposure",
                f"{where}.business_criticality",
                f"must equal the journey's criticality {journeys[entry['journey_id']]}",
            )
        if entry["journey_id"] in seen:
            out.add(sid, "exposure", f"{where}.journey_id", f"journey {_show(entry['journey_id'])} appears twice")
        seen.add(entry["journey_id"])
    expected = _top(list(journeys.values()))  # a journey without a link for this dependency is possibly exposed
    if basis != "no_exposure_input" and criticality != expected:
        out.add(
            sid,
            "exposure",
            f"{path}.priority.criticality",
            f"must be {expected}, the highest among all journeys (a journey with no link is possibly exposed)",
        )


def _check_baseline_and_restore(sc: dict, path: str, out: _Errors) -> None:
    sid = sc["id"]
    if sc["journey_baseline"] != journey_baseline_for(bool(sc["exposed_journeys"])):
        want = "skipped true with the standard note" if not sc["exposed_journeys"] else "skipped false with a null note"
        out.add(
            sid,
            "baseline",
            f"{path}.journey_baseline",
            f"must be the standard value for whether the scenario has exposed journeys ({want}; "
            f"the note is {JOURNEY_BASELINE_SKIPPED_NOTE!r} when skipped)",
        )
    restore = sc["restore_state"]
    if restore is None:
        if sc["result"] is not None:
            out.add(sid, "restore", f"{path}.restore_state", "a result needs the restore record; fill in restore_state")
        return
    where = f"{path}.restore_state"
    for field in ("method", "return_to_baseline"):
        if not _nonempty(restore[field]):
            out.add(sid, "restore", f"{where}.{field}", "must not be empty")
    classes = {m["class"] for m in sc["injection_methods"]}
    if _nonempty(restore["method"]) and classes and restore["method"] not in classes:
        out.add(
            sid,
            "restore",
            f"{where}.method",
            f"{_show(restore['method'])} is not one of the scenario's injection methods ({', '.join(sorted(classes))})",
        )


def _check_result(sc: dict, path: str, out: _Errors) -> None:
    result = sc["result"]
    if result is None:
        return
    sid, count = sc["id"], len(sc["expected_signals"])
    entries = result["observed_signals"]
    seen: set[int] = set()
    for i, entry in enumerate(entries):
        index = entry["signal"]
        if not 0 <= index < count:
            out.add(
                sid,
                "result",
                f"{path}.result.observed_signals[{i}].signal",
                f"index {index} is outside expected_signals (0 to {count - 1})",
            )
        elif index in seen:
            out.add(sid, "result", f"{path}.result.observed_signals[{i}].signal", f"index {index} is used twice")
        seen.add(index)
    where = f"{path}.result.outcome"
    if result["outcome"] == "pass":
        if count == 0:
            out.add(sid, "result", where, "pass needs at least one expected signal")
        elif seen != set(range(count)) or len(entries) != count:
            out.add(sid, "result", where, "pass needs exactly one entry per expected signal")
        if any(not e["observed"] for e in entries):
            out.add(sid, "result", where, "pass needs every signal observed")
    elif result["outcome"] == "not_observed" and count and not any(not e["observed"] for e in entries):
        out.add(sid, "result", where, "not_observed needs at least one signal with observed false")


def _check_priority(scenarios: list[dict], plan: dict, out: _Errors) -> None:
    expected = sorted(scenarios, key=sort_key)
    for i, (sc, want) in enumerate(zip(scenarios, expected, strict=True)):
        path = f"$.scenarios[{i}].priority"
        rank = sc["priority"]["rank"]
        if rank != i + 1:
            out.add(sc["id"], "priority", f"{path}.rank", f"must be {i + 1} (its position), got {rank}")
        if sc is not want and sc["id"] != want["id"]:
            out.add(
                sc["id"], "priority", f"$.scenarios[{i}]", f"out of order: sort order puts {_show(want['id'])} here"
            )
        rationale = sc["priority"]["rationale"]
        if not _nonempty(rationale):
            out.add(sc["id"], "priority", f"{path}.rationale", "must not be empty")
            continue
        unlinked = max(0, len(plan["journeys"]) - len(sc["exposed_journeys"]))
        want_text = rationale_for(
            sc["exposure_basis"], sc["priority"]["criticality"], proven_rank(sc), sc["status"], unlinked
        )
        if rationale != want_text:
            out.add(
                sc["id"],
                "priority",
                f"{path}.rationale",
                f"must be the generated text, which states the proof level the links support: {want_text!r}",
            )


def _rules(plan: dict, table: dict) -> list[str]:
    out = _Errors()
    scenarios = plan["scenarios"]
    _check_top(plan, scenarios, table, out)
    seen: set[str] = set()
    for i, sc in enumerate(scenarios):
        if sc["id"] in seen:
            out.add(sc["id"], "id", f"$.scenarios[{i}].id", f"duplicate scenario id {_show(sc['id'])}")
        seen.add(sc["id"])
    assumed = {sid for item in plan["assumptions"] for sid in item["scenario_ids"]}
    for i, sc in enumerate(scenarios):
        path = f"$.scenarios[{i}]"
        _check_identity(sc, path, plan, out)
        _check_signals(sc, path, out)
        _check_targets(sc, path, assumed, out)
        _check_methods(sc, path, table, out)
        _check_exposure(sc, path, plan, out)
        _check_baseline_and_restore(sc, path, out)
        _check_result(sc, path, out)
    _check_priority(scenarios, plan, out)
    return out.lines


def check_plan(plan: object, table: dict) -> list[str]:
    """One "<scenario id or $>: <rule>: <json path>: <detail>" per violation; schema errors alone. Never raises."""
    try:
        errors = validate(plan, load_schema())
        if errors:
            return [f"$: schema: {line}" for line in errors]
        assert isinstance(plan, dict)
        return _rules(plan, table)
    except RecursionError:
        return ["$: schema: the document is nested too deeply to check"]
    except Exception as exc:
        return [f"$: check: the checker could not process this document ({type(exc).__name__}: {str(exc)[:80]!r})"]

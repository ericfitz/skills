"""Render a chaos plan as one self-contained HTML page for humans building confidence in the plan.

Every string from the plan reaches the page through e(). No plan-derived string is placed in an attribute: class
names come from the fixed tables below (neutral fallback) and ids from the fixed section keys. The plan is checked
against the schema first, so an unknown enum value raises ValueError instead of being rendered.
"""

from pathlib import PurePath

from chaoslib.markup import details, e, page, plural
from chaoslib.schema import load_schema, validate

STATUS_LABEL = {"gap": "Gap", "partial": "Partial", "not_assessable": "Not assessable", "covered": "Covered"}
STATUS_CLASS = {"gap": "bad", "partial": "warn", "not_assessable": "muted", "covered": "ok"}
LINK_LABEL = {
    "reachable": "reachable",
    "not_reached": "not reached (treated as possibly exposed)",
    "unresolved": "unresolved (treated as possibly exposed)",
}
BASIS_LABEL = {
    "target": "target: every expected signal must be observed",
    "current": "current: record what is observed; remediation signals are target state",
}
OUTCOME_LABEL = {"pass": "pass", "fail": "fail", "not_observed": "not observed"}
OUTCOME_CLASS = {"pass": "ok", "fail": "bad", "not_observed": "warn"}
MUST_STEPS = {"identify_environment", "confirm_irreversible"}
NEUTRAL = "neutral"
NO_METHOD_ACTION = (
    "proposes a method (including how it will be restored) and gets the user's explicit confirmation before "
    "injecting, or skips the scenario"
)

STYLE = """
:root{color-scheme:light dark;--bg:#fff;--fg:#1c2126;--muted:#5b6670;--line:#d5dae0;--card:#f5f7f9;--bad:#a4262c;
--warn:#8a5a00;--ok:#1b6e3c;--notice:#fff4d6;--noticeline:#d9a400}
@media (prefers-color-scheme:dark){:root{--bg:#14181c;--fg:#e6e9ec;--muted:#9aa5ae;--line:#33393f;--card:#1d2328;
--bad:#ff8a8f;--warn:#e8b34a;--ok:#6fd199;--notice:#2c2615;--noticeline:#9a7a1c}}
body{margin:0 auto;max-width:62rem;padding:0 16px 3rem;background:var(--bg);color:var(--fg);
font:16px/1.5 system-ui,sans-serif}
h1{font-size:1.6rem;margin:1.2rem 0 .4rem}h2{font-size:1.25rem;margin:2rem 0 .6rem;border-bottom:1px solid var(--line)}
nav a{margin-right:1rem}code{font-family:ui-monospace,monospace;font-size:.9em;overflow-wrap:anywhere}
.tiles{display:flex;flex-wrap:wrap;gap:.6rem;margin:.8rem 0}
.tile{background:var(--card);border:1px solid var(--line);border-radius:6px;padding:.5rem .9rem;min-width:6rem}
.tile .value{display:block;font-size:1.6rem;font-weight:600}.tile .label{color:var(--muted);font-size:.85rem}
.notice{background:var(--notice);border:1px solid var(--noticeline);border-radius:6px;padding:.4rem 1rem;margin:1rem 0}
.notice h3{margin:.4rem 0}.must{border-left:4px solid var(--bad);padding-left:.6rem}
details{border:1px solid var(--line);border-radius:6px;margin:.5rem 0;background:var(--card)}
summary{cursor:pointer;padding:.5rem .8rem;overflow-wrap:anywhere}.detail-body{padding:0 1rem .8rem}
.detail-body h4{margin:1rem 0 .3rem}.bad{color:var(--bad)}.warn{color:var(--warn)}.ok{color:var(--ok)}
.muted{color:var(--muted)}.flag{border:1px solid var(--line);border-radius:4px;padding:0 .35rem;font-size:.8rem;
margin-left:.3rem}
.neutral{color:var(--fg)}dl{margin:.2rem 0}dt{font-weight:600}dd{margin:0 0 .3rem 1rem;overflow-wrap:anywhere}
li{overflow-wrap:anywhere}
"""


def _ul(items: list[str], cls: str | None = None) -> str:
    """A bulleted list; cls is a fixed class name for the items, never plan text."""
    attribute = f' class="{cls}"' if cls else ""
    return "<ul>" + "".join(f"<li{attribute}>{item}</li>" for item in items) + "</ul>" if items else ""


def _none(text: str) -> str:
    return f'<span class="muted">{e(text)}</span>'


def _scenarios(plan: dict) -> list[dict]:
    return plan["scenarios"]


def _executed_note(plan: dict, sentence: str, scope: str = "") -> str:
    """The generator executed nothing; results and restore records, when present, come from the executing agent."""
    scenarios = _scenarios(plan)
    if any(s["result"] is not None for s in scenarios):
        return (
            f"{sentence} The generator executed nothing; the results shown were recorded by the executing agent "
            "in the plan."
        )
    if any(s["restore_state"] is not None for s in scenarios):
        return (
            f"{sentence} The generator executed nothing; the restore records shown were recorded by the "
            "executing agent in the plan, and no results are recorded yet."
        )
    return f"{sentence} Nothing was executed{scope}."


def _banner(plan: dict) -> str:
    scenarios = _scenarios(plan)
    items = [_executed_note(plan, "This plan was generated from static analysis.")]
    ordering = plan["journey_ordering"]
    if not ordering["available"]:
        reason = ordering["reason"] if ordering["reason"] is not None else "Journey ordering is unavailable."
        items.append(f"Journey ordering is unavailable. {reason}")
    elif not plan["journeys"]:
        items.append(
            "The exposure contract lists no journeys, so scenarios are ordered by status alone and none has a "
            "criticality."
        )
    if plan["inputs"]["journey_source"] == "candidate":
        items.append(
            "The journeys are unconfirmed candidates, so the criticality ordering rests on candidates, not on "
            "journeys a person confirmed."
        )
    for name, entry in sorted(plan["coverage"]["categories"].items()):
        if entry["status"] in ("failed", "not-run"):
            items.append(
                f"{name}: {entry['status']}. No scenarios exist for this category; that is not a statement "
                "that nothing needs testing."
            )
    pending = sum(1 for s in scenarios if s["restore_state"] is not None and s["result"] is None)
    if pending:
        verb = "has" if pending == 1 else "have"
        items.append(
            f"{plural(pending, 'scenario')} {verb} a restore record but no result: a fault may still be active; "
            "restore and verify before anything else. If the fault was never injected, nothing needs restoring: "
            "set restore_state back to null, or run the scenario and record its result."
        )
    limited = sum(1 for s in scenarios if s["limited"])
    if limited:
        items.append(
            f"{plural(limited, 'limited scenario')} (not assessable): the handling could not be assessed, "
            "so these document behavior only."
        )
    no_method = sum(1 for s in scenarios if s["no_injection_method"])
    if no_method:
        items.append(
            f"{plural(no_method, 'scenario')} with no injection method: the executing agent {NO_METHOD_ACTION}."
        )
    irreversible = sum(1 for s in scenarios if s["all_methods_irreversible"])
    if irreversible:
        items.append(
            f"{plural(irreversible, 'scenario')} whose injection methods are all irreversible: explicit user "
            "confirmation is required before any is used."
        )
    unresolved_ids = {t["id"] for s in scenarios for t in s["targets"] if t["unresolved"]}
    unresolved_in = sum(1 for s in scenarios if any(t["unresolved"] for t in s["targets"]))
    if unresolved_ids:
        items.append(
            f"{plural(len(unresolved_ids), 'distinct unresolved target')} (in {plural(unresolved_in, 'scenario')}): "
            "the executing agent must locate each with the user before injecting."
        )
    skipped = len(plan["skipped_proposed"])
    if skipped:
        items.append(f"{plural(skipped, 'proposed finding')} skipped: not accepted, so no scenario was produced.")
    outside = sum(1 for s in scenarios if s["exposure_basis"] == "not_analyzed")
    if outside:
        items.append(
            f"{plural(outside, 'scenario')} for dependencies outside the exposure analysis, treated as "
            "possibly exposed to every journey."
        )
    unproven = sum(1 for s in scenarios for j in s["exposed_journeys"] if j["link_status"] != "reachable")
    unproven_in = sum(1 for s in scenarios if any(j["link_status"] != "reachable" for j in s["exposed_journeys"]))
    if unproven:
        items.append(
            f"{plural(unproven, 'journey link')} not proven reachable (not_reached or unresolved), in "
            f"{plural(unproven_in, 'scenario')}: unproven exposure is treated as possibly exposed, never as safe."
        )
    count = len(plan["assumptions"])
    if count:
        items.append(f"{plural(count, 'assumption')} recorded; see the Assumptions section.")
    return (
        '<div class="notice"><h3>Assumptions and limits</h3><ul>'
        + "".join(f"<li>{e(item)}</li>" for item in items)
        + "</ul>"
        '<p class="protocol-pointer"><strong>Before running anything, read the '
        '<a href="#protocol">run protocol</a>: the user must state that the environment is a test environment.'
        "</strong></p></div>"
    )


def _profile(plan: dict) -> str:
    profile = plan["environment_profile"]
    if not profile["supplied"]:
        return f"<p>Environment profile: {_none('not supplied; the executing agent asks for it')}</p>"
    name = profile["name"] if profile["name"] is not None else "unnamed"
    cloud = profile["cloud"] if profile["cloud"] is not None else "not given"
    addressing = [f"<code>{e(a['name'])}</code> = <code>{e(a['value'])}</code>" for a in profile["addressing"]]
    avoid = [
        f"<code>{e(d['resource'])}</code>: {e(d['reason']) if d['reason'] is not None else 'no reason recorded'}"
        for d in profile["do_not_touch"]
    ]
    return (
        f"<p>Environment profile: <strong>{e(name)}</strong>, cloud {e(cloud)}</p>"
        f"<h4>Addressing</h4>{_ul(addressing) or _none('none recorded')}"
        f"<h4>Do not touch</h4>{_ul(avoid) or _none('none recorded')}"
    )


def _coverage(plan: dict) -> str:
    rows = "".join(
        f'<li class="category"><code>{e(name)}</code>: {e(entry["status"])}</li>'
        for name, entry in sorted(plan["coverage"]["categories"].items())
    )
    return (
        "<h4>Categories analyzed</h4>"
        f'<ul class="coverage">{rows}</ul>'
        '<p class="muted">Only a discovered category produced scenarios; not-run and failed categories were not '
        "assessed.</p>"
    )


def _summary(plan: dict) -> str:
    scenarios = _scenarios(plan)
    counts = {status: sum(1 for s in scenarios if s["status"] == status) for status in STATUS_LABEL}
    # Every tile counts all scenarios by status, accepted proposed modes included; skipped proposed findings are not
    # scenarios and are never counted. The four tiles therefore sum to the scenario total.
    tiles = "".join(
        f'<div class="tile"><span class="value">{counts[status]}</span><span class="label">{label}</span></div>'
        for status, label in STATUS_LABEL.items()
    )
    ordering = plan["journey_ordering"]
    inputs = plan["inputs"]
    ref = plan["ref"]
    exposure_version = inputs["exposure_contract_version"]
    accepted = inputs["accepted_proposed"]
    facts = [
        f"Target: <code>{e(plan['target'])}</code>",
        "Ref: " + (f"<code>{e(ref['name'])}</code> at <code>{e(ref['commit'])}</code>" if ref else "not a ref run"),
        f"Plan contract version: {e(plan['contract_version'])}",
        "Journey ordering: "
        + ("available" if ordering["available"] else "unavailable")
        + (f" ({e(ordering['reason'])})" if ordering["reason"] is not None else ""),
        "Input contract versions: "
        f"resilience {e(inputs['resilience_contract_version'])}, synthesis {e(inputs['synthesis_contract_version'])}, "
        "exposure " + (e(exposure_version) if exposure_version is not None else "not supplied"),
        f"Accepted proposed modes: {plural(len(accepted), 'mode')}"
        + (": " + ", ".join(f"<code>{e(m)}</code>" for m in accepted) if accepted else ""),
        f"Journeys: {plural(len(plan['journeys']), 'journey', 'journeys')}"
        + (
            ": " + ", ".join(f"{e(j['id'])} {e(j['name'])} ({e(j['business_criticality'])})" for j in plan["journeys"])
            if plan["journeys"]
            else ""
        ),
    ]
    return (
        f"<p><strong>{plural(len(scenarios), 'scenario')}</strong> in priority order.</p>"
        f'<div class="tiles">{tiles}</div>'
        '<p class="muted tile-caption">Tiles count all scenarios by status, including accepted proposed modes; '
        "skipped proposed findings are not scenarios.</p>"
        f"{_banner(plan)}{_coverage(plan)}{_profile(plan)}{_ul(facts)}"
    )


def _flags(sc: dict) -> str:
    names = []
    if sc["proposed"]:
        names.append("proposed mode")
    if sc["limited"]:
        names.append("limited")
    if sc["no_injection_method"]:
        names.append("no injection method")
    if sc["all_methods_irreversible"]:
        names.append("all methods irreversible")
    if any(t["unresolved"] for t in sc["targets"]):
        names.append("unresolved target")
    if sc["exposure_basis"] == "not_analyzed":
        names.append("outside exposure analysis")
    return "".join(f'<span class="flag">{e(name)}</span>' for name in names)


def _target(target: dict) -> str:
    label = target["name"] if target["name"] is not None else target["id"]
    parts = [
        f"<strong>{e(label)}</strong> (<code>{e(target['id'])}</code>, {e(target['role'])}, {e(target['category'])})"
    ]
    if target["unresolved"]:
        reason = target["reason"] if target["reason"] is not None else "no reason recorded"
        parts.append(f'<div class="bad">Unresolved: {e(reason)}</div>')
    elif target["reason"] is not None:
        parts.append(f"<div>{e(target['reason'])}</div>")
    if target["descriptor"]:
        pairs = "".join(f"<dt>{e(d['name'])}</dt><dd>{e(d['value'])}</dd>" for d in target["descriptor"])
        parts.append(f"<dl>{pairs}</dl>")
    evidence = target["evidence"]
    if evidence:
        parts.append("Evidence:" + _ul([f"<code>{e(item)}</code>" for item in evidence]))
    elif not target["unresolved"]:
        parts.append(_none("no file:line evidence in the discovery contract"))
    return "".join(parts)


def _method(method: dict) -> str:
    if method["reversible"]:
        mark = "reversible"
    else:
        mark = '<strong class="bad">NOT reversible: confirmation required</strong>'
    return f"<code>{e(method['class'])}</code>: {e(method['description'])} ({mark}). Restore: {e(method['restore'])}"


def _signal(signal: dict) -> str:
    parts = [
        f"<strong>{e(signal['kind'])}</strong> ({e(signal['source'])}): {e(signal['description'])}",
        f"Check: {e(signal['check'])}",
        "Evidence: " + (f"<code>{e(signal['evidence'])}</code>" if signal["evidence"] is not None else "none"),
        f"Finding: <code>{e(signal['finding_id'])}</code>",
    ]
    if signal["conventions"]:
        conventions = [f"{e(c['description'])} (<code>{e(c['evidence'])}</code>)" for c in signal["conventions"]]
        parts.append("Conventions:" + _ul(conventions))
    return "<br>".join(parts[:4]) + "".join(parts[4:])


def _journey(journey: dict, names: dict[str, str]) -> str:
    name = names.get(journey["journey_id"])
    label = f"{e(journey['journey_id'])} {e(name)}" if name is not None else e(journey["journey_id"])
    return f"{label}: {e(journey['business_criticality'])}, link {LINK_LABEL.get(journey['link_status'], 'unknown')}"


def _exposure(sc: dict, names: dict[str, str]) -> str:
    basis = sc["exposure_basis"]
    lines = [_journey(j, names) for j in sc["exposed_journeys"]]
    if basis == "no_exposure_input":
        return _none("No journey ordering: no exposure contract was supplied.")
    note = ""
    if basis == "not_analyzed":
        note = (
            '<p class="not-analyzed"><strong>Not in the exposure analysis: treated as possibly exposed to every '
            "journey.</strong></p>"
        )
    return note + (_ul(lines, "journey") or _none("no exposed journeys recorded"))


def _baseline(sc: dict) -> str:
    note = sc["journey_baseline"]["note"]
    if note is None:
        return ""
    text = note
    if sc["exposure_basis"] == "not_analyzed":
        text += (
            " The dependency is not in the exposure analysis, so no journeys are listed although it ranks as "
            "possibly exposed to every journey; run the journeys you judge relevant."
        )
    return f'<p class="journey-baseline">{e(text)}</p>'


def _restore(sc: dict) -> str:
    state = sc["restore_state"]
    if state is None:
        return _none("not recorded")
    return (
        f"<p>Method <code>{e(state['method'])}</code>.</p><p>Return to baseline: {e(state['return_to_baseline'])}</p>"
    )


def _result(sc: dict) -> str:
    result = sc["result"]
    if result is None:
        return ""
    signals = sc["expected_signals"]
    rows = []
    for item in result["observed_signals"]:
        index = item["signal"]
        known = 0 <= index < len(signals)
        what = signals[index]["description"] if known else f"signal {index}"
        note = f" Note: {e(item['note'])}" if item["note"] is not None else ""
        rows.append(f"{e(what)}: {'observed' if item['observed'] else 'not observed'}.{note}")
    cls = OUTCOME_CLASS.get(result["outcome"], NEUTRAL)
    return (
        f'<div class="result"><h4>Result</h4><p class="outcome {cls}">'
        f"Outcome: {OUTCOME_LABEL.get(result['outcome'], 'unknown')}</p>{_ul(rows, 'obs')}</div>"
    )


def _scenario(sc: dict, names: dict[str, str], plan: dict) -> str:
    priority = sc["priority"]
    crit = priority["criticality"]
    if crit is None:
        crit = (
            "no journey ordering"
            if not plan["journey_ordering"]["available"]
            else "no journeys in the exposure contract"
        )
    cls = STATUS_CLASS.get(sc["status"], NEUTRAL)
    summary = (
        f'<span class="rank">#{e(priority["rank"])}</span> <code class="sid">{e(sc["id"])}</code> '
        f'<span class="status {cls}">{STATUS_LABEL.get(sc["status"], "Unknown")}</span> '
        f"{e(crit)}{_flags(sc)}"
    )
    methods = _ul([_method(m) for m in sc["injection_methods"]])
    if not methods:
        methods = _none(f"none: the executing agent {NO_METHOD_ACTION}")
    found = sc["finding"]
    finding = (
        f"<code>{e(found['id'])}</code>: {STATUS_LABEL.get(found['status'], 'Unknown')}, "
        f"confidence {e(found['confidence'])}"
    )
    body = (
        f"<p>{e(priority['rationale'])}</p>"
        f"<p>Dependency <code>{e(sc['dependency_id'])}</code> ({e(sc['dependency_name'])}), "
        f"failure mode <code>{e(sc['failure_mode'])}</code>, category {e(sc['category'])}.</p>"
        f"<h4>Targets</h4>{_ul([_target(t) for t in sc['targets']])}"
        f"<h4>Injection methods</h4>{methods}"
        f"<h4>Exposed journeys</h4>{_exposure(sc, names)}{_baseline(sc)}"
        f"<h4>Expected signals</h4>{_ul([_signal(s) for s in sc['expected_signals']]) or _none('none')}"
        f'<h4>Pass criterion</h4><p class="basis">Basis {BASIS_LABEL.get(sc["pass_criterion"]["basis"], "unknown")}. '
        f"{e(sc['pass_criterion']['description'])}</p>"
        f"<h4>Verify steps</h4><ol>{''.join(f'<li>{e(s)}</li>' for s in sc['verify_steps'])}</ol>"
        f'<h4>Finding</h4><p class="finding">{finding}</p>'
        f"<h4>Restore state</h4>{_restore(sc)}"
        f"{_result(sc)}"
    )
    return details(summary, body)


def _scenario_section(plan: dict) -> str:
    rule = f"<p>{e(load_schema()['properties']['scenarios']['description'])}</p>"
    return rule + _scenario_body(plan)


def _scenario_body(plan: dict) -> str:
    names = {j["id"]: j["name"] for j in plan["journeys"]}
    scenarios = _scenarios(plan)
    if not scenarios:
        limited = plan["skipped_proposed"] or any(
            entry["status"] in ("failed", "not-run") for entry in plan["coverage"]["categories"].values()
        )
        why = (
            "No scenario was generated; see the limits banner."
            if limited
            else "No scenario was generated: the resilience contract has no finding in a discovered category."
        )
        return f"<p>{plural(0, 'scenario')}. {_none(why)}</p>"
    return "".join(_scenario(sc, names, plan) for sc in scenarios)


def _protocol(plan: dict) -> str:
    steps = []
    for step in plan["run_protocol"]:
        cls = "must" if step["id"] in MUST_STEPS else NEUTRAL
        steps.append(f'<li class="{cls}"><strong>{e(step["title"])}</strong><br>{e(step["instruction"])}</li>')
    return (
        '<p class="must-assert"><strong>'
        "Before any injection the user must state explicitly that the environment is a test "
        "environment, and any irreversible action needs the user's explicit confirmation.</strong> The plan does "
        "not detect production.</p>"
        f"<ol>{''.join(steps)}</ol>"
    )


def _proposed(plan: dict) -> str:
    skipped = plan["skipped_proposed"]
    if not skipped:
        return "<p>No proposed findings were skipped.</p>"
    rows = [
        f"<code>{e(s['finding_id'])}</code> (dependency <code>{e(s['dependency_id'])}</code>, mode "
        f"<code>{e(s['failure_mode'])}</code>): {e(s['reason']) if s['reason'] is not None else 'no reason recorded'}"
        for s in skipped
    ]
    return (
        f"<p>{plural(len(skipped), 'proposed finding')} not accepted; none produced a scenario. Re-run the "
        f"generator with the mode accepted to include one.</p>{_ul(rows)}"
    )


def _assumptions(plan: dict) -> str:
    if not plan["assumptions"]:
        return "<p>No assumptions were recorded.</p>"
    rows = []
    for item in plan["assumptions"]:
        ids = ", ".join(f"<code>{e(i)}</code>" for i in item["scenario_ids"])
        rows.append(
            f"<strong>{e(item['claim'])}</strong><br>Why unconfirmed: {e(item['why_unconfirmed'])}<br>"
            f"Scenarios: {ids or 'none'}"
        )
    return _ul(rows)


def render_plan(plan: dict, title: str | None = None) -> str:
    """Render a schema-valid chaos plan; ValueError names the first schema violation (unknown enums included)."""
    errors = validate(plan, load_schema())
    if errors:
        raise ValueError(f"plan does not match the schema: {errors[0]}")
    if title is None:
        target = plan["target"]
        title = f"Chaos test plan: {PurePath(target).name or target}"
    sections = [
        ("summary", "Plan summary", _summary(plan)),
        ("scenarios", "Scenarios in priority order", _scenario_section(plan)),
        ("protocol", "Run protocol", _protocol(plan)),
        ("proposed", "Skipped proposed findings", _proposed(plan)),
        ("assumptions", "Assumptions", _assumptions(plan)),
    ]
    intro = [
        _executed_note(plan, "Generated from static analysis.", " against any environment"),
        "Scenarios appear in priority order. Open a scenario to see its evidence, methods and expected signals.",
    ]
    return page(title=title, intro=intro, sections=sections, style=STYLE)

"""Test plans and Arazzo workflows."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .html import e
from .model import anchor
from .system import dicts, not_run, raw_at, row, shown, table

if TYPE_CHECKING:
    from .render import Context

_VERDICT_ORDER = ("contradicted", "misleading", "untested", "missing", "weak", "unobservable", "covered")


def _strings(value: object) -> list[str]:
    return [e(v) for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _boundary(ctx: Context, scenarios: dict) -> str:
    boundary = scenarios.get("boundary")
    if not isinstance(boundary, dict):
        return "<h3>Integration boundary</h3><p>not supplied</p>"
    real, stubbed = _strings(boundary.get("real")), _strings(boundary.get("stubbed"))
    return (
        "<h3>Integration boundary</h3>"
        f"<p>{shown(boundary, 'description')}</p><p>{shown(boundary, 'rationale')}</p>"
        f'<ul class="tight"><li>Real: {", ".join(real) or "none recorded"}</li>'
        f"<li>Stubbed: {', '.join(stubbed) or 'none recorded'}</li></ul>"
        + raw_at(ctx, "scenarios", boundary, "boundary")
    )


def _scenario_rows(ctx: Context, scenarios: dict) -> str:
    groups: dict[str | None, list[tuple[int, dict]]] = {}
    for i, scenario in dicts(scenarios.get("scenarios")):
        journey = scenario.get("journey_id")
        groups.setdefault(journey if isinstance(journey, str) else None, []).append((i, scenario))
    known = list(ctx.model.ids["journey"])
    order = [j for j in known if j in groups] + [j for j in groups if j is not None and j not in known]
    order = list(dict.fromkeys(order)) + ([None] if None in groups else [])
    if not order:
        return "<p>No scenarios recorded.</p>"
    seen: set[str] = set()
    parts = []
    for journey_id in order:
        if journey_id is None:
            heading = "Cross-cutting"
        else:
            record = ctx.model.ids["journey"].get(journey_id)
            name = record.get("name") if isinstance(record, dict) else None
            heading = ctx.link("journey", journey_id, f"{journey_id} {name}" if name else journey_id)
        rows = []
        for i, scenario in groups[journey_id]:
            sid = scenario.get("id")
            ident = None
            if isinstance(sid, str) and sid not in seen:
                seen.add(sid)
                ident = anchor("scenario", sid)
            requirements = [
                ctx.link("requirement", r) for r in scenario.get("requirement_ids") or [] if isinstance(r, str)
            ]
            rows.append(
                row(
                    [
                        f"<code>{shown(scenario, 'id')}</code>",
                        shown(scenario, "title"),
                        shown(scenario, "priority"),
                        shown(scenario, "provenance"),
                        " ".join(requirements) or "none recorded",
                        raw_at(ctx, "scenarios", scenario, "scenarios", i),
                    ],
                    ident,
                )
            )
        parts.append(
            f"<h4>{heading}</h4>" + table(["Id", "Title", "Priority", "Provenance", "Requirements", "Raw data"], rows)
        )
    return "".join(parts)


def _gaps(ctx: Context, scenarios: dict) -> str:
    gaps = dicts(scenarios.get("coverage_gaps"))
    if not gaps:
        return "<h3>Coverage gaps</h3><p>No coverage gaps recorded.</p>"

    def rank(item: tuple[int, dict]) -> tuple[int, int]:
        verdict = item[1].get("verdict")
        return (_VERDICT_ORDER.index(verdict) if verdict in _VERDICT_ORDER else len(_VERDICT_ORDER), item[0])

    rows = []
    for i, gap in sorted(gaps, key=rank):
        gid, axis = gap.get("id"), gap.get("axis")
        if isinstance(gid, str) and axis in ("journey", "requirement"):
            ident = ctx.link(axis, gid)
        else:
            ident = e(gid) if gid is not None else "not supplied"
        rows.append(
            row(
                [
                    ident,
                    shown(gap, "axis"),
                    shown(gap, "verdict"),
                    raw_at(ctx, "scenarios", gap, "coverage_gaps", i),
                ]
            )
        )
    return "<h3>Coverage gaps</h3>" + table(["Id", "Axis", "Verdict", "Raw data"], rows)


def _chaos(ctx: Context) -> str:
    chaos = ctx.model.bundle.data("chaos-plan")
    if not isinstance(chaos, dict):
        return "<h3>Chaos scenarios</h3>" + not_run("chaos-plan.json")
    seen: set[str] = set()
    rows = []
    for i, scenario in dicts(chaos.get("scenarios")):
        cid = scenario.get("id")
        ident = None
        if isinstance(cid, str) and cid not in seen:
            seen.add(cid)
            ident = anchor("chaos", cid)
        dep = scenario.get("dependency_id")
        priority = scenario.get("priority") if isinstance(scenario.get("priority"), dict) else {}
        exposed = [
            ctx.link("journey", x["journey_id"])
            for _, x in dicts(scenario.get("exposed_journeys"))
            if isinstance(x.get("journey_id"), str)
        ]
        rows.append(
            row(
                [
                    f"<code>{shown(scenario, 'id')}</code>",
                    ctx.link("dependency", dep) if isinstance(dep, str) else shown(scenario, "dependency_id"),
                    shown(scenario, "failure_mode"),
                    shown(scenario, "status"),
                    shown(priority, "criticality"),
                    shown(priority, "rank"),
                    " ".join(exposed) or "none recorded",
                    raw_at(ctx, "chaos-plan", scenario, "scenarios", i),
                ],
                ident,
            )
        )
    body = (
        table(
            ["Id", "Dependency", "Failure mode", "Status", "Criticality", "Rank", "Exposed journeys", "Raw data"], rows
        )
        if rows
        else "<p>No chaos scenarios recorded.</p>"
    )
    return "<h3>Chaos scenarios</h3>" + body


def plans_section(ctx: Context) -> str:
    scenarios = ctx.model.bundle.data("scenarios")
    chaos = ctx.model.bundle.data("chaos-plan")
    count = len(dicts(scenarios.get("scenarios"))) if isinstance(scenarios, dict) else 0
    chaos_count = len(dicts(chaos.get("scenarios"))) if isinstance(chaos, dict) else 0
    parts = [ctx.summary("plans", f"{count} integration scenarios and {chaos_count} chaos scenarios.")]
    if isinstance(scenarios, dict):
        parts += [
            _boundary(ctx, scenarios),
            "<h3>Scenarios</h3>",
            _scenario_rows(ctx, scenarios),
            _gaps(ctx, scenarios),
        ]
    else:
        parts.append("<h3>Scenarios</h3>" + not_run("scenarios.json"))
    parts.append(_chaos(ctx))
    return "".join(parts)


def arazzo_section(ctx: Context) -> str:
    model = ctx.model
    arazzo = model.bundle.inputs.get("arazzo")
    if arazzo is None:
        return ctx.summary("arazzo", "No Arazzo workflows were supplied.") + not_run("an Arazzo file (arazzo.yaml)")
    parts = [ctx.summary("arazzo", f"{len(model.workflows)} Arazzo workflows.")]
    seen: set[str] = set()
    raw = arazzo.data["workflows"]
    rows = []
    for w in model.workflows:
        ident = None
        name_cell = f"<code>{e(w.workflow_id)}</code>"
        if w.workflow_id not in seen:
            seen.add(w.workflow_id)
            ident = anchor("workflow", w.workflow_id)
        else:
            name_cell += ' <span class="pill flag">duplicate id</span>'
        needs = [e(d) if d.startswith("$") else ctx.link("workflow", d) for d in w.depends_on]
        rows.append(
            row(
                [
                    name_cell,
                    "failure path" if w.kind == "failure" else "happy path",
                    str(len(w.steps)),
                    " ".join(needs) or "none",
                    ctx.link("journey", w.journey_id) if w.journey_id else "unlinked",
                    ctx.raw.control(raw[w.index], arazzo.name, f"/workflows/{w.index}"),
                ],
                ident,
            )
        )
    parts.append(table(["Workflow", "Kind", "Steps", "Depends on", "Journey", "Raw data"], rows))
    parts.append("<h3>Steps naming an operation the spec lacks</h3>")
    if model.coverage is None:
        parts.append("<p>OpenAPI spec not supplied, so step operations were not checked.</p>")
    elif not model.coverage.unknown_steps:
        parts.append("<p>none</p>")
    else:
        items = [
            f"{ctx.link('workflow', wf)} step <code>{e(step)}</code>: "
            + (f"<code>{e(op)}</code>" if op else "names no operation")
            for wf, step, op in model.coverage.unknown_steps
        ]
        parts.append('<ul class="tight">' + "".join(f"<li>{i}</li>" for i in items) + "</ul>")
    return "".join(parts)

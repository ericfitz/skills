"""Cross-contract id index, anchors and cite resolution. Reads only the bundle it is given."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .apis import Coverage, Workflow, coverage, read_operations, read_workflows
from .contractrefs import is_trimmed
from .inputs import Bundle

ANCHOR_KINDS = ("persona", "journey", "cluster", "scenario", "chaos", "workflow", "requirement", "dependency")

_UNSAFE = re.compile(r"[^A-Za-z0-9_-]")
# Cite prefix -> anchor kind; any other cite is a synthesis id.
_PREFIXES = {
    "journey": "journey",
    "persona": "persona",
    "cluster": "cluster",
    "scenario": "scenario",
    "chaos": "chaos",
    "workflow": "workflow",
    "requirement": "requirement",
}


def anchor(kind: str, identifier: str) -> str:
    """An HTML-safe, injective element id: unsafe characters become .<hex code point>."""
    if kind not in ANCHOR_KINDS:
        raise ValueError(f"unknown anchor kind {kind!r}")
    return f"{kind}-{_UNSAFE.sub(lambda m: f'.{ord(m.group()):x}.', identifier)}"


def _pointer(*parts: object) -> str:
    return "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in parts)


def _dicts(value: object) -> list[tuple[int, dict]]:
    return [(i, item) for i, item in enumerate(value) if isinstance(item, dict)] if isinstance(value, list) else []


def _strings(value: object) -> list[tuple[int, str]]:
    return [(i, item) for i, item in enumerate(value) if isinstance(item, str)] if isinstance(value, list) else []


@dataclass
class Model:
    bundle: Bundle
    ids: dict[str, dict[str, dict]] = field(default_factory=lambda: {k: {} for k in ANCHOR_KINDS})
    pointers: dict[tuple[str, str], tuple[str, str]] = field(default_factory=dict)
    kept: list[str] = field(default_factory=list)
    trimmed: list[str] = field(default_factory=list)
    cluster_of: dict[str, str] = field(default_factory=dict)
    journeys_of_persona: dict[str, list[str]] = field(default_factory=dict)
    links_of_journey: dict[str, list[dict]] = field(default_factory=dict)
    scenarios_of_journey: dict[str, list[str]] = field(default_factory=dict)
    chaos_of_journey: dict[str, list[str]] = field(default_factory=dict)
    workflows: list[Workflow] = field(default_factory=list)
    workflows_of_journey: dict[str, list[str]] = field(default_factory=dict)
    coverage: Coverage | None = None
    diagnostics: list[str] = field(default_factory=list)

    def exists(self, kind: str, identifier: str) -> bool:
        return identifier in self.ids.get(kind, {})

    def _add(self, kind: str, identifier: str, record: dict, name: str, pointer: str) -> None:
        if identifier not in self.ids[kind]:
            self.ids[kind][identifier] = record
            self.pointers[(kind, identifier)] = (name, pointer)


def _index_journeys(model: Model) -> None:
    bundle = model.bundle
    used_kind = next((k for k in ("journeys-doc", "journeys") if isinstance(bundle.data(k), dict)), None)
    if used_kind is None:
        return
    used = bundle.inputs[used_kind]
    for i, candidate in _dicts(bundle.data(used_kind).get("candidates")):  # type: ignore[union-attr]
        identifier = candidate.get("id")
        if not isinstance(identifier, str):
            continue
        first = not model.exists("journey", identifier)
        model._add("journey", identifier, candidate, used.name, _pointer("candidates", i))
        if first:
            (model.trimmed if is_trimmed(candidate) else model.kept).append(identifier)
    source_kind = "journeys" if isinstance(bundle.data("journeys"), dict) else used_kind
    source = bundle.inputs[source_kind]
    for i, candidate in _dicts(bundle.data(source_kind).get("candidates")):  # type: ignore[union-attr]
        identifier = candidate.get("id")
        if isinstance(identifier, str) and is_trimmed(candidate) and not model.exists("journey", identifier):
            model._add("journey", identifier, candidate, source.name, _pointer("candidates", i))
            model.trimmed.append(identifier)
    for i, cluster in _dicts(bundle.data(used_kind).get("clusters")):  # type: ignore[union-attr]
        identifier = cluster.get("id")
        if isinstance(identifier, str):
            model._add("cluster", identifier, cluster, used.name, _pointer("clusters", i))
        for _, journey_id in _strings(cluster.get("journey_ids")):
            if journey_id in model.kept and journey_id not in model.cluster_of and isinstance(identifier, str):
                model.cluster_of[journey_id] = identifier
    for journey_id in model.kept:
        persona_id = model.ids["journey"][journey_id].get("persona_id")
        if isinstance(persona_id, str):
            model.journeys_of_persona.setdefault(persona_id, []).append(journey_id)


def _index_personas(model: Model) -> None:
    bundle = model.bundle
    doc = bundle.inputs.get("journeys-doc")
    if doc is not None and bundle.embedded_personas() is not None:
        name, base = doc.name, ("personas", "personas")
    elif "personas" in bundle.inputs and bundle.personas() is not None:
        name, base = bundle.inputs["personas"].name, ("personas",)
    else:
        return
    for i, persona in _dicts((bundle.personas() or {}).get("personas")):
        if isinstance(persona.get("id"), str):
            model._add("persona", persona["id"], persona, name, _pointer(*base, i))


def _index_synthesis(model: Model) -> None:
    synthesis = model.bundle.synthesis()
    if synthesis is None:
        return
    name = model.bundle.inputs[model.bundle.synthesis_kind()].name

    def add(record: dict, pointer: str) -> None:
        if isinstance(record.get("id"), str):
            model._add("dependency", record["id"], record, name, pointer)

    for i, component in _dicts(synthesis.get("components")):
        add(component, _pointer("components", i))
    inventory = synthesis.get("inventory")
    categories = inventory.get("categories") if isinstance(inventory, dict) else None
    for category, body in categories.items() if isinstance(categories, dict) else []:
        for i, dep in _dicts(body.get("dependencies") if isinstance(body, dict) else None):
            add(dep, _pointer("inventory", "categories", category, "dependencies", i))
    graph = synthesis.get("graph")
    for i, node in _dicts(graph.get("nodes") if isinstance(graph, dict) else None):
        add(node, _pointer("graph", "nodes", i))


def _index_simple(model: Model, kind_input: str, key: str, anchor_kind: str) -> None:
    data = model.bundle.data(kind_input)
    if not isinstance(data, dict):
        return
    name = model.bundle.inputs[kind_input].name
    for i, record in _dicts(data.get(key)):
        if isinstance(record.get("id"), str):
            model._add(anchor_kind, record["id"], record, name, _pointer(key, i))


def _index_workflows(model: Model) -> list[str]:
    bundle = model.bundle
    lines: list[str] = []
    arazzo = bundle.inputs.get("arazzo")
    if arazzo is not None:
        model.workflows = read_workflows(arazzo.data, arazzo.name, model.ids["journey"])
        raw = arazzo.data["workflows"]  # read_workflows verified the shape
        first_index: dict[str, int] = {}
        for workflow in model.workflows:
            first = first_index.setdefault(workflow.workflow_id, workflow.index)
            if first != workflow.index:
                lines.append(
                    f"{arazzo.name}:$.workflows[{workflow.index}].workflowId: duplicate workflow identifier "
                    f"{workflow.workflow_id!r} (first at $.workflows[{first}].workflowId)"
                )
            model._add(
                "workflow",
                workflow.workflow_id,
                raw[workflow.index],
                arazzo.name,
                _pointer("workflows", workflow.index),
            )
            if workflow.journey_id is not None:
                model.workflows_of_journey.setdefault(workflow.journey_id, []).append(workflow.workflow_id)
    spec = bundle.inputs.get("openapi")
    if spec is not None:
        model.coverage = coverage(model.workflows, read_operations(spec.data, spec.name, lines))
    return lines


def _index_links(model: Model) -> None:
    bundle = model.bundle
    exposure = bundle.data("exposure")
    for _, link in _dicts(exposure.get("links") if isinstance(exposure, dict) else None):
        if isinstance(link.get("journey_id"), str):
            model.links_of_journey.setdefault(link["journey_id"], []).append(link)
    scenarios = bundle.data("scenarios")
    for _, scenario in _dicts(scenarios.get("scenarios") if isinstance(scenarios, dict) else None):
        if isinstance(scenario.get("journey_id"), str) and isinstance(scenario.get("id"), str):
            model.scenarios_of_journey.setdefault(scenario["journey_id"], []).append(scenario["id"])
    chaos = bundle.data("chaos-plan")
    for _, scenario in _dicts(chaos.get("scenarios") if isinstance(chaos, dict) else None):
        for _, exposed in _dicts(scenario.get("exposed_journeys")):
            journey_id, chaos_id = exposed.get("journey_id"), scenario.get("id")
            if isinstance(journey_id, str) and isinstance(chaos_id, str):
                listed = model.chaos_of_journey.setdefault(journey_id, [])
                if chaos_id not in listed:
                    listed.append(chaos_id)


def _input_diagnostics(model: Model) -> list[str]:
    """Diagnostics that need the built model: references into a contract that was supplied but does not hold the id
    (absent targets are not checked), edges of an unknown kind, and coverage gaps on an unknown axis."""
    bundle = model.bundle
    out: list[str] = []

    def check(kind: str, present: bool, identifier: object, name: str, path: str) -> None:
        if present and isinstance(identifier, str) and not model.exists(kind, identifier):
            out.append(f"{name}:{path}: unresolved {kind} identifier '{identifier}'")

    journeys_present = bundle.journeys() is not None
    docs_present = isinstance(bundle.data("docs"), dict)
    deps_present = bundle.synthesis() is not None
    scenarios = bundle.data("scenarios")
    if isinstance(scenarios, dict):
        name = bundle.inputs["scenarios"].name
        for i, scenario in _dicts(scenarios.get("scenarios")):
            check("journey", journeys_present, scenario.get("journey_id"), name, f"$.scenarios[{i}].journey_id")
            for j, req in _strings(scenario.get("requirement_ids")):
                check("requirement", docs_present, req, name, f"$.scenarios[{i}].requirement_ids[{j}]")
        for i, conflict in _dicts(scenarios.get("doc_code_conflicts")):
            check(
                "requirement",
                docs_present,
                conflict.get("requirement_id"),
                name,
                f"$.doc_code_conflicts[{i}].requirement_id",
            )
        for i, gap in _dicts(scenarios.get("coverage_gaps")):
            axis = gap.get("axis")
            kind = {"journey": "journey", "requirement": "requirement"}.get(axis) if isinstance(axis, str) else None
            if kind is None:
                out.append(f"{name}:$.coverage_gaps[{i}].axis: unknown axis {axis!r}; id not linked")
            else:
                check(
                    kind,
                    journeys_present if kind == "journey" else docs_present,
                    gap.get("id"),
                    name,
                    f"$.coverage_gaps[{i}].id",
                )
    exposure = bundle.data("exposure")
    if isinstance(exposure, dict):
        name = bundle.inputs["exposure"].name
        for i, link in _dicts(exposure.get("links")):
            check("journey", journeys_present, link.get("journey_id"), name, f"$.links[{i}].journey_id")
            check("dependency", deps_present, link.get("dependency_id"), name, f"$.links[{i}].dependency_id")
    resilience = bundle.data("resilience")
    if isinstance(resilience, dict):
        name = bundle.inputs["resilience"].name
        for i, finding in _dicts(resilience.get("findings")):
            check("dependency", deps_present, finding.get("dependency_id"), name, f"$.findings[{i}].dependency_id")
    chaos = bundle.data("chaos-plan")
    if isinstance(chaos, dict):
        name = bundle.inputs["chaos-plan"].name
        for i, scenario in _dicts(chaos.get("scenarios")):
            check("dependency", deps_present, scenario.get("dependency_id"), name, f"$.scenarios[{i}].dependency_id")
            for j, exposed in _dicts(scenario.get("exposed_journeys")):
                check(
                    "journey",
                    journeys_present,
                    exposed.get("journey_id"),
                    name,
                    f"$.scenarios[{i}].exposed_journeys[{j}].journey_id",
                )
    synthesis = bundle.synthesis()
    if synthesis is not None:
        name = bundle.inputs[bundle.synthesis_kind()].name
        graph = synthesis.get("graph")
        for i, edge in _dicts(graph.get("edges") if isinstance(graph, dict) else None):
            if edge.get("kind") not in ("depends_on", "relates_to"):
                out.append(f"{name}:$.graph.edges[{i}].kind: unknown edge kind {edge.get('kind')!r}; edge not drawn")
    arazzo = bundle.inputs.get("arazzo")
    if arazzo is not None:
        for workflow in model.workflows:
            for j, dependency in enumerate(workflow.depends_on):
                # A "$sourceDescriptions..." runtime expression names a workflow in another document.
                if not dependency.startswith("$"):
                    check("workflow", True, dependency, arazzo.name, f"$.workflows[{workflow.index}].dependsOn[{j}]")
            for j, step in enumerate(workflow.steps):
                ref = step.workflow_ref
                if ref is not None and not ref.startswith("$"):
                    check("workflow", True, ref, arazzo.name, f"$.workflows[{workflow.index}].steps[{j}].workflowId")
    return out


def build_model(bundle: Bundle) -> Model:
    model = Model(bundle)
    _index_journeys(model)
    _index_personas(model)
    _index_synthesis(model)
    _index_simple(model, "docs", "requirements", "requirement")
    _index_simple(model, "scenarios", "scenarios", "scenario")
    _index_simple(model, "chaos-plan", "scenarios", "chaos")
    api_lines = _index_workflows(model)
    _index_links(model)
    model.diagnostics = [*bundle.diagnostics, *_input_diagnostics(model), *api_lines]
    return model


def resolve_cite(model: Model, cite: str) -> tuple[str, str] | None:
    """Resolve a cite to (anchor kind, id), or None when the target is unknown or its contract was not supplied."""
    prefix, sep, rest = cite.partition(":")
    kind = _PREFIXES.get(prefix) if sep else None
    if kind is not None:
        return (kind, rest) if model.exists(kind, rest) else None
    return ("dependency", cite) if model.exists("dependency", cite) else None
